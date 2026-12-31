"""`dispatch land`: what waits in the queue at `main` lands, whoever queued it, and each dispatch ends.

The queue is `forge.QUEUE` on a pull request, and what a member of it lands by
is its ready record (`ready`), which names commits. `land` goes round until
nothing in the queue can move — or, for a named pull request, until it has
settled (`_Lander.round`) — and each round reads the queue whole from the forge:

1.  It closes out what has merged and carries the label still, whoever landed
    it, and leaves out what its record no longer covers (`merge.check`). What
    something holds (`holds`) keeps its place, and no more is done for it.
2.  It takes the train that stands on `main`'s tip already, or builds one: the
    members whose own runs were green, from the front of the queue, each
    rebased onto the one below it. A member none of whose runs says anything is
    given one, on `main` alone.
3.  It pushes them, waits for the checks of the train's top, whose tree holds
    every member, and moves `main` to it: by a fast-forward, which the
    protection of `main` takes only to a commit whose required checks passed
    (github.md §3).

**The deploy is followed once nothing in the queue can move — or, for a named
pull request, once it has settled** — and without the lock that keeps a second
landing on this machine waiting (`land`, `deploy`). A queue-wide landing exits
immediately when another live queue-wide landing already holds the lock on this
machine; otherwise it exits once its deploy finishes unless a member waited for
the deploy chain to be at rest or remained held behind an open deploy alert that
the deploy may have cleared.

**What lands was built here, from the records as they stand.** No commit is
taken because it is on a branch: each is made again from the reviewed ones
(`merge.Repository.rebuild`), and right before `main` moves each member and
what holds it are read again. The same commits on the same `main` come out
with the same ids, so a train that stands is recognized by building it, whoever
pushed it: a lander that died is taken up, and two landers on two machines
watch one run where each would have started its own. Nothing else rests on that.
Two that read the queue at different moments build different trains; a push
names the commit each branch had and lands whole or not at all, so one of them
goes round again, and what each may move `main` to is the same in either case.

**A lander that stops leaves nothing to undo.** The branches of a train stand
on one another until somebody lands next, and the label says what waits. So
there is no handler here, and no state but the forge's, save two things a
round tells the next: what a red top was made of, and what landed.

**After a red top** the front member lands by itself before another train is
built, and each other gets a run of its own on `main`. One that is red by
itself is left out; so of two that are green apart and red together, the
second is, once `main` holds the first.

**A lander judges by the rules `main` has, or stops.** It compares those it
runs with those of the `main` it has just fetched each time it reads the
members, before it leaves one out, and again before it moves `main`. The move
is a fast-forward, so a `main` that took other rules after that reading, from
outside the train, refuses it.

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

from . import holds, products, ready
from .claim import Precondition
from .deploy import Chain, ChainForge, Stopped
from .forge import LEDGER, MAIN, MERGED, QUEUE, Bucket, Check, ForgeError, Issue, PullRequest, Run, Wait
from .holds import Holds, Member
from .merge import Repository, Thread, check, close_out, closing, closing_as_described, opener
from .prcheck import Dispatched, PullUnreadable, dispatched
from .record import RecordUnreadable, Waiver

log = logging.getLogger(__name__)

#: The most pull requests one train holds: what a person can read of one
#: deploy, and what one red top sends back.
TRAIN = 8

#: What a landing says that finds nothing in the queue.
EMPTY = 'nothing is queued, so nothing lands: `dispatch merge <pr> <head> --queue` queues a pull request'
#: Why the pull request a landing was given has not landed, where the landing did not find it in the queue.
UNQUEUED = (
    'it was not in the queue as this landing read it: another landing left it out, and says why beside its ready '
    'record, or its label was taken off, or went on so lately that the forge did not list it yet. '
    '`dispatch merge <pr> <head> --queue` queues it again'
)

#: The name of a stack preview's check: preview.yml's `preview` job, a matrix
#: over the stacks a change touches, reports `preview (<stack>)` for each, or
#: `preview` alone where no stack is touched and the job is skipped whole.
PREVIEW = re.compile(r'preview(?: \(.+\))?')
#: The workflows whose runs a landing reads: the required contexts are jobs of theirs, and so are the previews.
JUDGING = frozenset({'checks', 'preview'})


def _refused(branch: str, why: ForgeError) -> bool:
    """Whether git says in `why` that `branch` is what kept a push of several from being made.

    It gives each of them as rejected, and says of the others that the push was atomic.
    """
    return (
        re.search(rf'(?m)^ ! \[[a-z ]+\] +\S+ -> (?:refs/heads/)?{re.escape(branch)} \((?!atomic )', str(why))
        is not None
    )


class LandForge(ChainForge, Protocol):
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


def _for_one[One: int | PullRequest | Member, **P, R](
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


def _silent(_: str) -> None:
    """Default phase callback when no lock holder status is updated."""


def _unblockable(target: int, members: Sequence[Member], free: Sequence[Member], hold: Holds) -> bool:
    """Whether members that can already land can clear every hold on `target`, directly or in turn."""
    landable = {m.number: m for m in free}
    while target not in landable:
        closed = {number for m in landable.values() for number in closing(m.pull, m.dispatch)}
        repaired = hold.alert is None or any(hold.alert.number in m.names for m in landable.values())
        added = False
        for member in members:
            if member.number in landable:
                continue
            repairs = hold.alert is not None and hold.alert.number in member.names
            if not repairs and any(issue.number not in member.names for issue in hold.blocking):
                continue
            if not repaired and not repairs:
                continue
            if member.lower is not None and member.lower not in landable:
                continue
            if any(b.repository != LEDGER or b.number not in closed for b in hold.blockers.get(member.number, ())):
                continue
            landable[member.number] = member
            added = True
        if not added:
            return False
    return True


@dataclass
class _Lander:
    """The landings of one `land`."""

    forge: LandForge
    repository: Repository
    chain: Chain
    #: The dispatcher session that lands, which the `end` records name.
    session: str
    wait: Wait
    built: products.Products
    #: The rules this run judges by (`merge.rules`).
    rules: Mapping[str, str]
    #: The pull request this landing was asked for; None for a queue-wide landing.
    pull: int | None = None
    #: Whether the queue has been read.
    read: bool = False
    #: The commit of `main` this round builds on.
    main: str = ''
    #: The front of a train whose top was red, until it has landed or is left out.
    first: int | None = None
    #: The members of such a train that have had no run of their own since.
    apart: set[int] = field(default_factory=set[int])
    #: What `main` was moved to for each member, by this run.
    landed: dict[int, str] = field(default_factory=dict[int, str])
    #: What `main` was last moved to, by this run.
    moved: str | None = None
    #: Why each pull request that this run left out was.
    out: dict[int, str] = field(default_factory=dict[int, str])
    #: What each pull request that keeps its place in the queue waits for, as the last round had it.
    held: dict[int, str] = field(default_factory=dict[int, str])
    #: The pull request that lands once the deploy chain is at rest.
    behind: int | None = None
    #: Whether the last round saw an open deploy alert.
    deploy_alert: bool = False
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
    #: Callback reporting the current phase to the lock holder status file.
    _note: Callable[[str], None] = field(default=_silent, repr=False)

    def land(self, note: Callable[[str], None] = _silent) -> None:
        """Go round until nothing in the queue can move, or `pull` settles; a round the forge fails retries up to `Wait.head`.

        What goes on failing for one pull request alone is then gone on
        without, and what fails otherwise is `Stopped`.
        """
        self._note = note
        self.behind = None
        try:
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
                        raise Stopped(f'{exc}. What waits is still queued, and `dispatch land` goes on') from exc
                    self._note('waiting for the forge after an error')
                    log.warning('the round failed, going round again: %s', exc)
                    self.wait.sleep(self.wait.poll)
                    continue
                if not again:
                    return
        finally:
            self._note = _silent

    def round(self) -> bool:
        """One round, from the reading of the queue; whether another may move what this one did not."""
        self._note('reading the queue')
        self.deploy_alert = False
        queued = self.forge.queued()
        seen_queued = set(queued)
        if not queued and not self.read:
            log.info(EMPTY)
        self.read = True
        self.owed = {number: self.aside[number] for number in queued if number in self.aside}
        members = self._queue([number for number in queued if number not in self.aside], need=self.pull)
        if self.pull is not None and self.pull not in {m.number for m in members}:
            self.held.clear()
            return False
        judged = {m.number: self._judge(m, m.head, m.past) for m in members if self._own_position(m, members)}
        self.apart -= judged.keys()
        for member in list(members):
            verdict = judged.get(member.number, _PLACED)
            if verdict.verdict is Verdict.RED:
                members.remove(member)
                self._leave_out(member, f'Its own run at {member.head} failed: {", ".join(verdict.red)}.')
        if self.pull is not None and self.pull not in {m.number for m in members}:
            self.held.clear()
            return False
        late = {number for number, verdict in judged.items() if verdict.verdict is Verdict.LATE}
        self.held = {m.number: self.held[m.number] for m in members if m.number in self.held}
        hold = self._holds(members)
        self.deploy_alert = hold.alert is not None
        self._ask()
        free = self._free(members, hold)
        if self.pull is not None and self.pull in self.held and not _unblockable(self.pull, members, free, hold):
            return False
        if self.first not in {m.number for m in free} - late:
            self.first = None
        train = self._standing(free) if self.first is None else {}
        if not hold.fit(list(train)):
            train = {}
        if any(commit != m.head for m, commit in train.items()):
            top = list(train)[-1]
            if self._judge(top, top.head).verdict is Verdict.PENDING:
                self._note(f'waiting for the checks of another lander at #{top.number}')
                log.info(
                    'waiting for the checks of another lander at the head of #%d, built otherwise than here', top.number
                )
                self.wait.sleep(self.wait.poll)
                return True
            train = {}
        train = train or self._train(free, judged, hold)
        alone = self._alone([m for m in free if m not in train], judged)
        if self.pull is not None and (self.pull in self.out or self.pull in self.owed):
            return False
        if not self._push({**train, **alone}):
            return True
        for member, commit in alone.items():
            self._run_again(member, commit)
        if train:
            self._land(train)
            return self.behind is None
        waiting = alone | {m: m.head for m in free if judged.get(m.number, _PLACED).verdict is Verdict.PENDING}
        if not waiting:
            # What only another member of the queue could free waits for that one, which stays.
            _ = self._free(free, hold, among=())
            # The front of a red train that could not go by itself is out of the way of the others now.
            return self.first is not None
        self._note(f'waiting for the own runs of {_numbers([m.number for m in waiting])}')
        log.info('waiting for the own runs of %s', _numbers([m.number for m in waiting]))
        while all(self._judge(m, head, m.past).verdict is Verdict.PENDING for m, head in waiting.items()):
            now_queued = set(self.forge.queued())
            self.failing = None
            if now_queued - seen_queued or any(m.number not in now_queued for m in waiting):
                break
            self.wait.sleep(self.wait.poll)
        return True

    # -- the queue -------------------------------------------------------------

    def _queue(self, numbers: Sequence[int], *, need: int | None = None) -> list[Member]:
        """Those of `numbers` that wait to land, in that order, once `main` is fetched.

        One that merged is closed out, and one that cannot land is left out.
        Raises `Stopped` before it judges any by other rules than `main` has.
        With `need`, skips remaining open pull requests once `need` is absent
        from them, save any whose reviewed change just landed as `main` moved.
        """
        pulls = [self._pull(number) for number in numbers]
        if any(pull.state != MERGED for pull in pulls):
            self.repository.fetch()
            self.main = self.repository.main()
            pulls = [self._settled(pull) for pull in pulls]
        for pull in pulls:
            if pull.state == MERGED:
                self._close(pull)
        waiting = [pull for pull in pulls if pull.state != MERGED]
        if need is not None and not any(pull.number == need for pull in waiting):
            waiting = [pull for pull in waiting if pull.number in self.landed]
        if waiting:
            self._same_rules()
        members: list[Member] = []
        for pull in waiting:
            try:
                member = self._member(pull)
            except RecordUnreadable as exc:
                self.owed[pull.number] = f'it stays in the queue, since a record of its issue does not read: {exc}'
                continue
            if member is not None:
                members.append(member)
        return members

    def _same_rules(self) -> None:
        """Raise `Stopped` where `main`, as it was last fetched, has other rules than this run judges by."""
        there = self.repository.rules(self.main)
        differ = sorted(name for name in {*there, *self.rules} if there.get(name) != self.rules.get(name))
        if differ:
            raise Stopped(
                f'`main` has other rules than this landing runs ({", ".join(differ)}), so it judges nothing '
                'more, and what waits is still queued. Bring this checkout to `main` (dispatch.md §2 rule 4), and '
                'start `dispatch land` again'
            )

    def _holds(self, members: Sequence[Member]) -> Holds:
        """What holds pull requests on the forge now, `members` among them."""
        return Holds(self.chain.alert(), holds.blocking(self.forge), {m.number: self._blockers(m) for m in members})

    @_for_one
    def _blockers(self, member: Member) -> tuple[Issue, ...]:
        return holds.blockers(self.forge, member.issue)

    def _ask(self) -> None:
        """Have the ledger ask for the approval that a deploy waits at, which the landings behind it do not wait for."""
        try:
            _ = self.chain.asks()
        except ForgeError as exc:
            log.warning('the approval that a deploy waits at is asked for in a later round: %s', exc)

    def _free(self, members: Sequence[Member], hold: Holds, among: Sequence[Member] | None = None) -> list[Member]:
        """Those of `members` that nothing holds above the ones before them, or above `among`; `held` says why each other is."""
        free: list[Member] = []
        for member in members:
            why = hold.on(member, free if among is None else among)
            if why is None:
                free.append(member)
                _ = self.held.pop(member.number, None)
            elif self.held.get(member.number) != why:
                log.info('#%d stays in the queue, and %s', member.number, why)
                self.held[member.number] = why
        return free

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
        self._note(f'waiting for the forge to read #{pull.number} as merged')
        log.info('waiting for the forge to read #%d as merged (usually seconds)', pull.number)
        seen = [pull]

        def settled() -> bool:
            seen.append(self.forge.pull_request(pull.number))
            return seen[-1].state == MERGED or seen[-1].head != pull.head

        self._until(pull.number, f'the forge to read #{pull.number} as merged', settled)
        self.repository.have(seen[-1].head)
        return seen[-1]

    @_for_one
    def _member(self, pull: PullRequest) -> Member | None:
        """`pull` as a member of the queue; None where it is not one any longer, and is left out, or has landed."""
        number = pull.number
        try:
            dispatch = self._dispatch(pull)
        except PullUnreadable as exc:
            log.warning('taking `%s` off #%d, which nothing on the ledger speaks for: %s', QUEUE, number, exc)
            self.out[number] = str(exc)
            self.forge.unlabel_pull(number, QUEUE)
            return None
        thread = Thread.of(pull, dispatch)
        landed = self.landed.pop(number, None)
        if landed is not None:
            newer = (
                f'Its reviewed change landed on `main` as {landed}. It stays open at {pull.head}, pushed as '
                '`main` moved, and the commits after the reviewed ones have not landed.'
            )
            self._answer(pull, thread, newer)
            return None
        stands = ready.latest(thread.number, thread.comments(self.forge), number)
        if stands is None:
            self._answer(pull, thread, f'No ready record of it stands on #{thread.number}.')
            return None
        self.repository.have(stands.head)
        # Read after the record, since what that names may stand on a later `main` than this round's: a session of this
        # machine fetches before it posts one.
        main = self.repository.main()
        refusals = check(self.forge, self.repository, pull, dispatch, stands, main)
        why = '\n'.join(f'- {refusal}' for refusal in refusals)
        if any(refusal.precondition in {Precondition.HEAD, Precondition.CLOSED} for refusal in refusals):
            self._answer(pull, thread, why)
            return None
        start = stands.start or main
        on = self.repository.base(stands.head, start, pull.head)
        assert on is not None, '`check` refuses a head that is no rebase of the reviewed one'
        member = Member(
            pull=pull,
            dispatch=dispatch,
            stands=stands,
            lower=holds.lower(self.forge, stands),
            own=tuple(self.repository.own(stands.head, start)),
            on=on,
        )
        if refusals:
            self._leave_out(member, why)
            return None
        return member

    def _dispatch(self, pull: PullRequest) -> Dispatched | None:
        """The live dispatch of the open `pull`, or the ended one whose issue is to be answered on; None for a bump."""
        try:
            return opener(self.forge, pull)
        except (PullUnreadable, RecordUnreadable):
            if pull.by_renovate:
                raise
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
    def _leave_out(self, member: Member, why: str) -> None:
        """Leave `member` out, its branch back at its reviewed head where other pull requests' commits are under it."""
        if not self._own_position(member):
            self.repository.push({member.pull.branch: (member.head, member.stands.head)})
        self._answer(member.pull, Thread.of(member.pull, member.dispatch), why)

    @_for_one
    def _answer(self, pull: PullRequest, thread: Thread, why: str) -> None:
        """Say on `thread` why `pull` leaves the queue, once for each ready record, and take the label off last."""
        log.warning('#%d is left out: %s', pull.number, why)
        self.out[pull.number] = why
        if not ready.answered(thread.number, thread.comments(self.forge), pull.number):
            thread.say(self.forge, ready.left_out(pull.number, why))
        self.forge.unlabel_pull(pull.number, QUEUE)

    # -- the train -------------------------------------------------------------

    @_for_one
    def _own_position(self, member: Member, members: Sequence[Member] = ()) -> bool:
        """Whether what ran at the member's head was a run of its own.

        Nothing stands under its commits but `main`, or what it was reviewed
        on, and it is not the bottom one of a train that a lander put under
        another of `members`, whose run was cancelled for the top's.
        """
        if member.head == member.stands.head:
            return True
        return member.head not in {m.on for m in members} and self.repository.contains(self.main, member.on)

    @_for_one
    def _rebuild(self, member: Member, onto: str) -> str | None:
        return self.repository.rebuild(member.own, onto)

    def _standing(self, members: Sequence[Member]) -> dict[Member, str]:
        """The longest train of `members` that stands on the tip of `main`, each as it is built here; empty for none.

        One that is built on another stands in it above that one alone.
        """

        def above(commit: str, under: frozenset[int]) -> list[Member]:
            stacked = [
                [m, *above(m.head, under | {m.number})]
                for m in members
                if m.on == commit and (m.lower is None or m.lower in under)
            ]
            return max(stacked, key=len) if stacked else []

        chain = above(self.main, frozenset())
        train: dict[Member, str] = {}
        for member in chain if len(chain) > 1 else []:
            train[member] = self._rebuild(member, list(train.values())[-1] if train else self.main) or ''
        return train

    def _train(self, members: Sequence[Member], judged: Mapping[int, _Judged], hold: Holds) -> dict[Member, str]:
        """The next train, the bottom member first, each with the commit it is built as; empty where none can go.

        A member that stands on others' commits was green before it was put
        there. One that conflicts with a member below it, which may not land,
        keeps its place, and is judged against `main` alone.
        """
        train: dict[Member, str] = {}
        for member in members:
            if self.first not in (None, member.number):
                continue
            green = judged.get(member.number, _PLACED).verdict is Verdict.GREEN and member.number not in self.apart
            why = hold.on(member, list(train))
            if why is not None:
                log.info('the train goes without #%d, which %s', member.number, why)
            elif self.first is None and not green:
                log.info('the train goes without #%d, whose own run is not green', member.number)
            elif train and (member.past or not hold.fit([*train, member])):
                break
            else:
                commit = self._rebuild(member, list(train.values())[-1] if train else self.main)
                if commit is not None:
                    train[member] = commit
                else:
                    log.info('#%d conflicts with %s', member.number, _numbers([m.number for m in train]) or 'main')
                if member.past or len(train) == TRAIN:
                    break
        return train

    def _alone(self, members: Sequence[Member], judged: Mapping[int, _Judged]) -> dict[Member, str]:
        """Each of `members` that has to have a run of its own, with the commit to run at; one that conflicts is left out."""
        alone: dict[Member, str] = {}
        for member in members:
            verdict = judged.get(member.number, _PLACED).verdict
            if member.lower is not None:
                # It is judged on that one until it has landed.
                if verdict is Verdict.SILENT:
                    alone[member] = member.head
                continue
            commit = self._rebuild(member, self.main)
            if commit is None:
                repair = (
                    'Renovate writes the branch anew, and that head takes a review (dispatch.md §2.1).'
                    if member.dispatch is None
                    else 'it goes back to the agent that opened it as a fix cycle (dispatch.md §2 rule 3).'
                )
                self._leave_out(member, f'It conflicts with `main` at {self.main}: {repair}')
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

    def _push(self, placed: Mapping[Member, str]) -> bool:
        """Have the forge hold each member's branch at the commit beside it; False where somebody else moved one first."""
        moving = {m: commit for m, commit in placed.items() if commit != m.head}
        if not moving:
            return True
        self._note(f'pushing {_numbers([m.number for m in moving])}')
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
    def _reported(self, member: Member, commit: str) -> None:
        """Wait until the forge reports `commit`, which was pushed, as the member's head."""
        self._note(f"waiting for the forge to report {commit[:12]} as #{member.number}'s head")
        self._until(
            member.number,
            f'the forge to report {commit} as its head',
            lambda: self.forge.pull_request(member.number).head == commit,
        )

    # -- the checks ------------------------------------------------------------

    @_for_one
    def _judge(self, member: Member, head: str, past: Collection[str] = ()) -> _Judged:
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
    def _run_again(self, member: Member, head: str) -> None:
        """Run again what was cancelled at `head`, where nothing there says anything and none is under way."""
        if self._judge(member, head).verdict is not Verdict.SILENT:
            return
        self._note(f'waiting for the cancelled checks of #{member.number} to start again')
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

    def _land(self, train: Mapping[Member, str]) -> None:
        """Move `main` to the train's top once its checks pass; the next round reads what came of it, whatever that is."""
        *below, top = train
        commit, numbers = train[top], [m.number for m in train]
        past = () if below else top.past
        self._run_again(top, commit)
        carried = f' (for {_numbers(numbers)})' if below else ''
        self._note(f'waiting for the checks of #{top.number} at {commit[:12]}{carried}')
        log.info(
            'waiting for the checks at %s, the head of #%d, which stand for %s: as long as the slowest of them, and %d '
            'minutes from their start at most',
            commit[:12],
            top.number,
            _numbers(numbers),
            self.wait.round // 60,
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
        self._note(f'landing {_numbers(numbers)}')
        onto = self.main
        now = {m.number: m for m in self._queue([n for n in self.forge.queued() if n in numbers])}
        stands = all(
            n in now and (now[n].head, now[n].stands) == (train[m], m.stands)
            for m, n in zip(train, numbers, strict=True)
        )
        if not stands or self.main != onto:
            log.info('main, or a member of the train, moved in the wait')
            return
        hold = self._holds(list(now.values()))
        if not hold.fit([now[n] for n in numbers]):
            log.info('something holds a member of the train that did not when it was built')
            return
        if hold.by_itself(now[top.number]) and self.chain.busy():
            self.behind = top.number
            log.info('#%d lands once the deploy chain is at rest, so that its deploy carries nothing else', top.number)
            return
        log.info('moving main to %s, the head of #%d, which lands %s', commit, top.number, _numbers(numbers))
        try:
            self.forge.fast_forward(commit)
        except ForgeError as exc:
            if self.forge.main() == onto:
                raise
            log.info('main moved first: %s', exc)
            return
        self.chain.expect(commit)
        self.landed |= {m.number: head for m, head in train.items()}
        self.moved = commit

    def _close(self, pull: PullRequest) -> None:
        """Close out the merged `pull`, its label last; what stops it is said at the end, and stops no landing."""
        number = pull.number
        self._note(f'closing out #{number}')
        try:
            dispatch = opener(self.forge, pull)
            if dispatch is None:
                log.info('#%d is merged, and a bump has no dispatch to end', number)
                self.forge.unlabel_pull(number, QUEUE)
                return
            dispatch = closing_as_described(pull, dispatch)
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
    pull: int | None = None,
    wait: Wait | None = None,
    built: products.Products,
    rules: Mapping[str, str],
) -> dict[int, str]:
    """Land what is in the queue, close out what of it has merged, and follow the deploy; what did not land, with why.

    With `pull`, it ends once the deploy that carries that pull request has
    ended, whoever landed it, or once that one is left out or held. Without,
    it exits immediately when another live queue-wide landing already holds the
    lock on this machine; otherwise it lands what can move, follows the deploy
    that carries what moved (or the run under way when nothing did), and exits
    once that deploy ends unless a member waited for the deploy chain to be at
    rest or remained held behind an open deploy alert that the deploy may have
    cleared.

    One landing moves the queue at a time on a machine, and none holds
    another off while it waits for a deploy. `built` is where a close-out
    finds the directory of each dispatch it ends. `rules` are those this
    process judges by (`merge.rules`), read as it started. Raises `Stopped`
    where `main` has others while a pull request waits, where a call goes on
    failing, and, with everything else done, where the queue holds what this
    could not move for another reason than a hold, a close-out is owed, or the
    deploy did not succeed.
    """
    wait = wait or Wait()
    chain = Chain(forge, repository, wait)
    lander = _Lander(forge, repository, chain, session, wait, built, rules, pull=pull)
    stopped: list[str] = []
    try:
        _until_deployed(lander, pull)
    except Stopped as exc:
        stopped.append(str(exc))
    waiting = dict(lander.held)
    if lander.behind is not None:
        waiting[lander.behind] = 'waits for the deploy chain to be at rest, so that its deploy carries nothing else'
    out = {n: why for n, why in lander.out.items() if n not in lander.landed} | {
        n: f'it stays in the queue, and {why}' for n, why in waiting.items()
    }
    for number, why in out.items():
        log.info('#%d has not landed: %s', number, why)
    # What stopped the landing is said last, where a reader of the log's end finds it.
    undone = [f'#{number}: {why}' for number, why in lander.owed.items()] + stopped
    if undone:
        raise Stopped('\n'.join(undone))
    return out


def _left_queue(lander: _Lander, pull: int) -> Callable[[], bool]:
    """Predicate for a named landing waiting on the lock: True once `pull` leaves the queue."""

    def check() -> bool:
        try:
            pr = lander.forge.pull_request(pull)
        except ForgeError as exc:
            log.warning('asking the forge about #%d again while waiting for the lock: %s', pull, exc)
            return False
        if pr.queued:
            return False
        if pr.state == MERGED:
            log.info('#%d merged while waiting for the landing lock; following its deploy', pull)
        else:
            log.info('#%d left the queue while waiting for the landing lock', pull)
        return True

    return check


def _until_deployed(lander: _Lander, pull: int | None) -> None:
    """Land, and follow the deploy, until what `land` was asked for is done."""
    followed: str | None = None
    stop = _left_queue(lander, pull) if pull is not None else None
    while True:
        lander.behind = None
        with lander.repository.alone(lander.session, pull=pull, wait=lander.wait, stop=stop) as note:
            if note is not None:
                lander.land(note)
            else:
                lander.held.clear()
                if pull is None:
                    return
        if pull is not None:
            landed = lander.chain.patient(lambda: lander.forge.pull_request(pull))
            if landed.state == MERGED:
                lander.held.clear()
                lander.behind = None
                _ = lander.chain.follow(landed.landed)
                return
        if lander.behind is not None and pull not in {*lander.out, *lander.owed}:
            lander.chain.rest()
            continue
        fresh = lander.moved if lander.moved != followed else None
        if pull is not None:
            if pull in lander.held and fresh is not None and lander.deploy_alert:
                _ = lander.chain.follow(fresh)
                followed = lander.moved
                continue
            if pull not in {*lander.out, *lander.held, *lander.owed}:
                lander.out[pull] = UNQUEUED
            return
        waited = lander.chain.follow(fresh)
        followed = lander.moved
        if not (lander.held and lander.deploy_alert and (fresh is not None or waited)):
            return
