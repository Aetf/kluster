"""`dispatch merge`: pull requests land on `main` as one train, by one update of it, and their dispatches end.

`land` is one landing from its first check to its last close-out, and a pull
request asked for alone is a train of one. It checks each member
(`merge.check`), takes one turn at `main` for them all (`turn`), checks them
again once the turn has come, since a review, a head or a claim can move in
that wait, has them landed (`_Train`), and closes each out (`merge.close_out`).

**A member lands from its ready record** (`ready`), which `_Train` posts on its
issue once a fetch has told what the member is built on, before anything of it
is rewritten or pushed, and which has to be the latest of the pull request
still as `main` is asked to move. One that says the same stands already is not
posted again. From then on what a run that dies leaves is told by the forge,
and the close-out is any session's to finish.

`_Train` stacks the members in the order given, the first on the forge's
`main` and each next one on the head below it, and pushes every branch. The
top's tree then holds every member, so its required checks and its stack
previews judge them all: the runs of the members below it are cancelled, at
the heads this run pushed and no other. Once the top's have passed, `main` is
moved to it by a fast-forward asked for with no force. `main`'s protection
takes one only to a commit whose required contexts are green (github.md §3),
and refuses one that is behind, where another merge moved `main` in the wait;
the train then goes round again, at most `ATTEMPTS` times.

**What stands for the run a member below the top does not have** is its review
and the gate of the agent that opened it, at its reported head, and the
comparison that the head pushed is that change on the commit below it and
nothing else (`merge.own_commits`). A member whose branch conflicts in its place is left
out, with each member built on it, and one that does not compare stops the
train.

**What is pushed is what was compared, and nobody else's work is moved.** A
member carries the commit its branch was last compared at (`_Member.at`),
which each rewrite here moves on to its own result once that compares. A
bookmark is rewritten, and pushed, only while it names that commit, and the
forge's head has to be that commit from then until `main` moves.

**However it ends, each member that did not land has a branch of its own
commits alone**, here and on the forge, and no label of the turn: one that was
pushed onto another's is put back on `main`, and one that never was is set
back where it stood. After a red top every one of them is put back, and each
member's own run then names the one at fault. A run that is killed puts
nothing back: the next one finds the members' own commits in the stack it
left, and takes them up.

The waits are bounded (`Wait`), and a wait that runs out is a stop-loss, never
a verdict on the checks.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol

from . import products, ready, turn
from .brief import FrontMatter
from .claim import Precondition, Refusal, Refused
from .forge import MERGED, Bucket, Check, ForgeError, PullRequest, Run, Update, Wait, said
from .merge import (
    Asked,
    Checked,
    MergeForge,
    Own,
    Repository,
    StackUntold,
    Stopped,
    check,
    close_out,
    not_landing,
    own_commits,
    refuse_claimed_since,
    refused_late,
    starts_after,
    to_end,
)
from .prcheck import PullUnreadable
from .ready import Ready
from .record import RecordUnreadable, Waiver

log = logging.getLogger(__name__)

#: The most pull requests one train holds: what a person can read of one
#: deploy, and what one red top sends back.
TRAIN = 8

#: How many times a train goes round while `main` moves under it.
ATTEMPTS = 3

#: The name of a stack preview's check: preview.yml's `preview` job, a matrix
#: over the stacks a change touches, reports `preview (<stack>)` for each, or
#: `preview` alone where no stack is touched and the job is skipped whole.
PREVIEW = re.compile(r'preview(?: \(.+\))?')
#: Where the forge puts a check that did not pass: failed, or cancelled.
RED = frozenset({Bucket.FAIL, Bucket.CANCEL})
#: The workflows whose runs a landing reads: the required contexts are jobs of theirs, and so are the previews.
JUDGING = frozenset({'checks', 'preview'})

#: How a stop on a red preview no word names says the way through.
_WAY = (
    'A preview red for an outside reason, such as a provider outage or a missing credential, goes past only on the '
    "operator's word naming it, `--operator-word '<quote>' --past '<check>'` for each, given with every pull request "
    'it stands for, whose end record quotes it'
)


class NoTrain(ValueError):
    """The pull requests asked for make no train; nothing was read of them or changed."""


class TrainForge(MergeForge, turn.TurnForge, Protocol):
    """The forge, with what landing a train takes."""

    def required_checks(self, number: int) -> list[Check]:
        """Every check the protection of `forge.MAIN` requires, at the pull request's head: pending while not reported."""
        ...

    def main(self) -> str:
        """The full SHA of `forge.MAIN`'s tip."""
        ...

    def fast_forward(self, commit: str) -> None:
        """Move `forge.MAIN` to `commit`, never by force: a `ForgeError` where its protection or its tip refuses it."""
        ...

    def updates(self) -> list[Update]:
        """The latest moves of `forge.MAIN`, as many as one listing holds."""
        ...

    def holds(self, commit: str, ancestor: str) -> bool:
        """Whether `ancestor` is `commit` or below it, both of them commits the forge has."""
        ...

    def running(self, heads: Collection[str]) -> list[Run]:
        """The runs of a pull request's workflows at one of `heads` that have not ended."""
        ...

    def cancel(self, run: int) -> None:
        """Ask for a run to be cancelled."""
        ...


# -- the previews --------------------------------------------------------------


def _red_previews(checks: Sequence[Check]) -> list[Check]:
    return [c for c in checks if PREVIEW.fullmatch(c.name) and c.bucket in RED]


def _named(check: Check, head: str) -> str:
    """A check that did not pass, by its name, what it reported, the head, and its run."""
    return f'{check.name} {check.bucket} at {head}' + (f', run {check.link}' if check.link else '')


def _unlicensed(red: Sequence[Check], asked: Asked) -> list[Check]:
    """The previews of `red` the operator's word given with `asked` does not name."""
    return [c for c in red if asked.word is None or c.name not in asked.word.past]


def _judged_by(forge: TrainForge, pull: PullRequest) -> int:
    """The pull request whose stack previews judged the landing of `pull`, which has merged.

    A train lands by one move of `main` to its top's head, whose previews
    judged every member, the ones below having theirs cancelled. So it is the
    pull request at whose head the move that brought `pull`'s head onto
    `main` ended. It is `pull` itself where it was that top, and where no move
    listed brought its head: the forge landed it, which writes its commits
    anew, or it landed before the oldest one listed. The commits are compared
    on the forge, since the checkout may hold none of them.
    """
    for update in forge.updates():
        if not forge.holds(update.after, pull.head):
            break
        # A later move holds the head as well, both after it and before.
        if not forge.holds(update.before, pull.head):
            return forge.headed(update.after) or pull.number
    return pull.number


# -- the waits -----------------------------------------------------------------


def _wait(what: str, deadline: float, wait: Wait, done: Callable[[], bool]) -> None:
    """Read `done` until it holds or `deadline` passes, when it raises `Stopped`.

    A read the forge fails is logged and read again: one failed call is no
    answer to what is waited for.
    """
    while True:
        try:
            if done():
                return
        except ForgeError as exc:
            log.warning('reading %s failed, reading again: %s', what, exc)
        if wait.clock() >= deadline:
            raise Stopped(f'the wait for {what} ran out')
        wait.sleep(wait.poll)


def _answer[T](what: str, wait: Wait, read: Callable[[], T]) -> T:
    """What `read` answers, read again while the forge fails it, for as long as an answer of the forge's may take."""
    answers: list[T] = []

    def answered() -> bool:
        answers.append(read())
        return True

    _wait(what, wait.clock() + wait.head, wait, answered)
    return answers[0]


def _settled(what: str, read: Callable[[], list[Check]], deadline: float, wait: Wait) -> list[Check]:
    """Read `read` until it reports a check and none of them is pending, and return that reading."""
    seen: list[Check] = []

    def finished() -> bool:
        checks = read()
        if checks != seen:
            seen[:] = checks
            log.info('  %s', ', '.join(f'{c.name}: {c.bucket}' for c in checks) or 'none reported yet')
        return bool(checks) and all(c.bucket is not Bucket.PENDING for c in checks)

    _wait(what, deadline, wait, finished)
    return seen


# -- the train -----------------------------------------------------------------


@dataclass
class _Member:
    """A pull request of a train, and where this run has it."""

    asked: Asked
    pull: PullRequest
    #: The front matter it was checked under.
    front: FrontMatter
    #: The commit this run last compared with the reported one, or left its branch at: what the forge holds until its
    #: branch here is read, and what its bookmark here names from then on.
    at: str
    #: Where the change of its reported head starts (`merge.starts_after`).
    start: str | None = None
    #: The member that is, where it is built on one of this train.
    built_on: _Member | None = None
    #: Its own commits here, and what they stand on; None until this run has read them.
    own: Own | None = None
    #: What they stood on when this run read them.
    stood: str = ''
    #: The ready record it lands from; None until this run has found its own commits.
    ready: Ready | None = None
    #: Why it is left out of the train, where it is.
    out: str | None = None
    #: Whether its branch has to be put back where it does not land: it stands on another's commits, or runs of its
    #: own were cancelled at its head.
    astray: bool = False
    #: Whether `main` holds it.
    landed: bool = False

    @property
    def number(self) -> int:
        return self.asked.number

    @property
    def branch(self) -> str:
        return self.pull.branch


def _numbers(members: Sequence[_Member]) -> str:
    return ', '.join(f'#{m.number}' for m in members)


@dataclass
class _Train:
    """The landing of one or more pull requests by one fast-forward of `main`."""

    forge: TrainForge
    repository: Repository
    #: The dispatcher session that lands them, which holds the dispatch of each.
    session: str
    wait: Wait
    held: turn.Turn
    #: Every member, the bottom one first, those left out among them.
    members: list[_Member]
    #: The commit of `main` the members were last stacked on; empty until they are.
    main: str = ''
    #: The heads this run pushed.
    pushed: set[str] = field(default_factory=set[str])
    #: The runs it asked to be cancelled.
    cancelled: set[int] = field(default_factory=set[int])
    #: What landed and where each other member is, once `land` has ended.
    said: str = ''

    def land(self) -> tuple[str, ...]:
        """Land the members, those left out aside, and put back the rest.

        It returns the stack previews at the top it went past on the
        operator's word, each named. `Stopped` where nothing landed, or where
        the forge does not say that each of them merged.
        """
        try:
            passed = self._rounds()
        except Stopped as exc:
            raise Stopped(f'{exc}. {self._put_back()}') from exc
        except ForgeError as exc:
            again = 'dispatch merge ' + ' --then '.join(m.asked.arguments() for m in self.members)
            raise Stopped(f'{exc}. {self._put_back()}. `{again}` takes it up again') from exc
        except BaseException:
            log.warning('stopping. %s', self._put_back())
            raise
        log.info('%s', self._put_back())
        return passed

    def _rounds(self) -> tuple[str, ...]:
        for attempt in range(1, ATTEMPTS + 1):
            log.info('fetching (attempt %d of %d)', attempt, ATTEMPTS)
            self._read()
            stack = self._stack()
            self._push(stack)
            passed = self._move_main(stack)
            if passed is not None:
                return passed
        raise Stopped(f'{_numbers(self.members)} did not land in {ATTEMPTS} attempts, main moving each time')

    def _fetch(self) -> None:
        self.repository.fetch()
        main = self.repository.commit('main@origin')
        if main is None:
            raise Stopped('main@origin names no commit here')
        self.main = main

    def _read(self) -> None:
        """Find each member's own commits here, and refuse a branch that is another's work, here or on the forge."""
        self._fetch()
        for member in self.members:
            if member.out is None:
                _answer(f"#{member.number}'s head", self.wait, lambda member=member: self._still_stands(member))
                self._find(member)
                self._post(member)

    def _post(self, member: _Member) -> None:
        """Have the ready record the member lands from stand on its issue, as the latest of its pull request."""
        asked, issue = member.asked, member.front.issue
        member.ready = Ready(
            session=self.session,
            pull=member.number,
            head=asked.reported,
            start=member.start,
            remains=None if member.front.closes else asked.remains,
            word=asked.word,
        )
        try:
            standing = ready.latest(issue, self.forge.comments(issue), member.number)
        except RecordUnreadable as exc:
            log.warning('posting a ready record over one that does not read: %s', exc)
            standing = None
        if standing != member.ready:
            log.info('posting the ready record of #%d on #%d', member.number, issue)
            self.forge.comment(issue, member.ready.render())

    def _find(self, member: _Member) -> None:
        """Find the member's own commits here, what it is built on, and whether the forge's head of it is astray.

        `Stopped` where its branch here is another's work, and `Refused`
        where nothing says which commits are its own.
        """
        number, reported = member.number, member.asked.reported
        below = self.members[: self.members.index(member)]
        beneath = {m.number: m.asked.reported for m in below}
        try:
            member.start = _answer(
                f'what #{number} is stacked on',
                self.wait,
                lambda: starts_after(self.forge, self.repository, reported, beneath),
            )
        except StackUntold as exc:
            raise refused_late(number, Refusal(Precondition.HEAD, str(exc))) from exc
        member.built_on = next((m for m in below if m.asked.reported == member.start), None)
        # Of the forge's head, so before the branch here is read, which may be another's work by now.
        member.astray = member.astray or not self._alone(member) or self._cut_short(member)
        if not self._compare(member):
            raise Stopped(
                f'the bookmark {member.branch} here holds another change than {reported}, or names no single '
                'commit, and the push would carry it'
            )
        assert member.own is not None
        member.stood = member.own.on

    def _still_stands(self, member: _Member) -> None:
        """Raise `Stopped` unless the forge holds the member as this run left it, open to a merge."""
        pull = self.forge.pull_request(member.number)
        if pull.state == MERGED:
            member.landed = True
            raise Stopped(
                f'#{member.number} was merged by another hand while this command ran: '
                f'`dispatch merge {member.asked.arguments()}` closes it out'
            )
        unfit = not_landing(pull)
        if unfit is not None:
            raise Stopped(unfit)
        if pull.head != member.at:
            raise Stopped(
                f"#{member.number}'s head is {pull.head}, not {member.at}: someone else moved the branch (§2 rule 8)"
            )

    def _compare(self, member: _Member) -> bool:
        """Take the commit the member's bookmark here names, where that holds its reported change; False where not."""
        tip = self.repository.tips().get(member.branch)
        own = own_commits(self.repository, member.asked.reported, member.start, tip.commit) if tip is not None else None
        if tip is None or own is None:
            return False
        member.at, member.own = tip.commit, own
        return True

    def _alone(self, member: _Member) -> bool:
        """Whether the forge's head is the reported one, or stands on `main`, or on a lower one that stays."""
        own = own_commits(self.repository, member.asked.reported, member.start, member.at)
        if member.at == member.asked.reported or own is None:
            return True
        under = [self.repository.fork(member.at)]
        if member.built_on is not None and not member.built_on.astray:
            under.append(self.repository.fetched(member.built_on.branch))
        return own.on in under

    def _rewrite(self, member: _Member, rewrite: Callable[[], None]) -> None:
        """Rewrite the member's branch here, while it is as this run left it, and follow it and each one it carries along.

        A bookmark that comes to name anything but the member's reported
        change, or a conflict of it, is not followed: somebody moved it
        meanwhile, and `_send` refuses it.
        """
        before = self.repository.tips()
        if not self._unmoved(member):
            raise Stopped(f'the bookmark {member.branch} here is not at {member.at}: someone else moved the branch')
        rewrite()
        after = self.repository.tips()
        for other in self.members:
            was, now = before.get(other.branch), after.get(other.branch)
            if was is None or now is None or was.commit != other.at or was.change != now.change:
                continue
            reported, start = other.asked.reported, other.start
            if self.repository.conflicted(now.commit) or own_commits(self.repository, reported, start, now.commit):
                other.at = now.commit

    def _place(self, member: _Member, onto: str) -> bool:
        """Rebase the member's own commits here onto `onto`; False where they conflict there.

        `Stopped` where the branch does not stand there after, since somebody
        moved it as it was rebased.
        """
        assert member.own is not None
        count = member.own.count
        self._rewrite(member, lambda: self.repository.rebase(member.branch, member.at, count, onto))
        member.own = Own(count, onto)
        if not self.repository.contains(member.at, onto):
            raise Stopped(f'the bookmark {member.branch} here is not the change reviewed: someone else moved it')
        return not self.repository.conflicted(member.at)

    def _place_alone(self, member: _Member) -> bool:
        """Rebase the member's own commits here onto `main`, or onto the member it is built on where that has not landed.

        Where somebody moved that one, they go onto the commit of it that
        they were built on. False where they conflict, and then they stand
        where they were built.
        """
        lower = member.built_on
        built = member.start or self.repository.fork(member.asked.reported)
        if lower is None or lower.landed:
            onto = self.main
        else:
            onto = lower.at if self._unmoved(lower) or member.start is None else member.start
        if self._place(member, onto):
            return True
        if built is not None:
            _ = self._place(member, built)
        return False

    def _renew(self, member: _Member) -> None:
        self._rewrite(member, lambda: self.repository.renew(member.branch, member.at))

    def _unmoved(self, member: _Member) -> bool:
        """Whether the member's bookmark here names the commit this run left there, its reported change."""
        tip = self.repository.tips().get(member.branch)
        return tip is not None and tip.commit == member.at

    def _stack(self) -> list[_Member]:
        """Stack the members, each on the one below it, leaving out what cannot stand there; the bottom one first."""
        stack: list[_Member] = []
        for member in self.members:
            if member.out is not None:
                continue
            lower = member.built_on
            if lower is not None and lower.out is not None:
                self._leave_out(member, f'is built on #{lower.number}, which is left out')
                continue
            log.info('rebasing %s onto %s', member.branch, _numbers(stack[-1:]) or "the forge's main")
            if self._place(member, stack[-1].at if stack else self.main):
                stack.append(member)
            elif self._place_alone(member):
                self._leave_out(member, f'conflicts with {_numbers(stack)}')
            else:
                self._leave_out(
                    member, 'conflicts with main, and goes back to the agent that opened it as a fix cycle (§2 rule 4)'
                )
        if not stack:
            raise Stopped('no pull request is left to land')
        top = stack[-1]
        if self.repository.fetched(top.branch) == top.at and self._cut_short(top):
            log.info("#%d's runs at %s were cancelled, so its head is made anew", top.number, top.at[:12])
            self._renew(top)
        return stack

    def _leave_out(self, member: _Member, why: str) -> None:
        self.held.leave(member.number)
        member.out = why
        log.warning('#%d %s: it is left out', member.number, why)

    def _cut_short(self, member: _Member) -> bool:
        """Whether a job of a run that judges the forge's head of `member` was cancelled, so that the run judges nothing.

        What such a run ends in says no more, and may come minutes later:
        `checks` is reported once every job it needs has ended.
        """
        checks = _answer(f"#{member.number}'s checks", self.wait, lambda: self.forge.checks(member.number))
        return any(c.bucket is Bucket.CANCEL and c.workflow in JUDGING for c in checks)

    def _push(self, stack: Sequence[_Member]) -> None:
        self._send(stack)
        log.info('waiting for the forge to report the heads of %s', _numbers(stack))
        _wait(
            f'the forge to report {", ".join(f"{m.at} as the head of #{m.number}" for m in stack)}',
            self.wait.clock() + self.wait.head,
            self.wait,
            lambda: all(self.forge.pull_request(m.number).head == m.at for m in stack),
        )
        if len(stack) == 1:
            # On `main` by itself, at a head whose runs are its own.
            stack[0].astray = False

    def _send(self, members: Sequence[_Member]) -> None:
        """Have the forge hold each member's branch at the commit it was left at, compared again right before.

        `Stopped` where one here is another change, or where the push left another commit.
        """
        for member in members:
            if not self._unmoved(member):
                raise Stopped(f'the bookmark {member.branch} here is not the change reviewed: someone else moved it')
        members = [m for m in members if self.repository.fetched(m.branch) != m.at]
        if not members:
            return
        for member in members:
            member.astray = member.astray or member.own is None or member.own.on != self.main
        log.info('pushing %s', ', '.join(m.branch for m in members))
        self.repository.push([m.branch for m in members])
        pushed = {m.number: self.repository.fetched(m.branch) for m in members}
        self.pushed |= {m.at for m in members if pushed[m.number] == m.at}
        astray = ', '.join(f'#{m.number} at {pushed[m.number]}' for m in members if pushed[m.number] != m.at)
        if astray:
            raise Stopped(f'what the push left is not what was compared, since someone else moved the branch: {astray}')

    def _thin(self, below: Sequence[_Member]) -> None:
        """Cancel what still runs at the heads of `below` that this run pushed.

        One that goes on costs its runners and nothing else, so a call that
        fails is logged and no more.
        """
        heads = {m.at: m for m in below if m.at in self.pushed}
        if not heads:
            return
        try:
            running = self.forge.running(heads.keys())
        except ForgeError as exc:
            log.warning('reading the runs below the top failed: %s', exc)
            return
        for run in running:
            if run.id in self.cancelled:
                continue
            log.info('cancelling the run of %s at #%d, %s', run.name, heads[run.head].number, run.head[:12])
            self.cancelled.add(run.id)
            heads[run.head].astray = True
            try:
                self.forge.cancel(run.id)
            except ForgeError as exc:
                log.warning('the run %d was not cancelled: %s', run.id, exc)

    def _move_main(self, stack: Sequence[_Member]) -> tuple[str, ...] | None:
        """Move `main` to the top once its checks and previews pass; None where another merge moved `main` first.

        It returns the red previews it went past on the operator's word, each
        named. Right before the move it reads again whether each member still
        stands on the forge as this run left it, open to a merge, and what is
        live on the issues it closes. A move the forge refuses with `main`
        where it was stops it.
        """
        top = stack[-1]
        deadline = self.wait.clock() + self.wait.checks

        def required() -> list[Check]:
            self._thin(stack[:-1])
            return self.forge.required_checks(top.number)

        self._checks(top, required, deadline)
        passed = self._previews(stack, deadline)
        for member in stack:
            _answer(f'#{member.number} as it stands', self.wait, lambda member=member: self._last_look(member))
        log.info('moving main to %s, the head of #%d, which lands %s', top.at[:12], top.number, _numbers(stack))
        try:
            self.forge.fast_forward(top.at)
        except ForgeError as exc:
            log.warning('the forge did not move main: %s', exc)
            main = _answer("main's tip", self.wait, self.forge.main)
            if main == self.main:
                raise Stopped(f'the forge did not move main to {top.at}, the head of #{top.number}: {exc}') from exc
            if main != top.at:
                log.info('main moved to %s under the train, going round again', main[:12])
                return None
        for member in stack:
            member.landed = True
        log.info('main is at %s; waiting for %s to read as merged (usually seconds)', top.at, _numbers(stack))
        _wait(
            f'the forge to report {_numbers(stack)} as merged',
            self.wait.clock() + self.wait.head,
            self.wait,
            lambda: all(self._merged(m) for m in stack),
        )
        return passed

    def _merged(self, member: _Member) -> bool:
        """Whether the forge reads the member as merged.

        `Stopped`, with its issue told, where a head pushed as `main` moved
        keeps it open: its reviewed change has landed, and what was pushed has
        not.
        """
        pull = self.forge.pull_request(member.number)
        if pull.state != MERGED and pull.head != member.at:
            newer = (
                f'{member.pull.url} landed on main as {member.at}, the change that was reviewed. It stays open at '
                f'{pull.head}, pushed as main moved, and the commits after the reviewed ones have not landed'
            )
            # The wait reads again after a failed call, and a comment whose answer was lost stands.
            if not said(self.forge, member.front.issue, newer):
                self.forge.comment(member.front.issue, f'{newer}.')
            raise Stopped(newer)
        return pull.state == MERGED

    def _last_look(self, member: _Member) -> None:
        self._still_stands(member)
        assert member.ready is not None, 'a member is stacked once its record is posted'
        refuse_claimed_since(self.forge, member.pull, member.front, member.ready)

    def _checks(self, top: _Member, required: Callable[[], list[Check]], deadline: float) -> None:
        """Wait for the required checks of `top` to finish; `Stopped` on any that failed."""
        log.info(
            "waiting for #%d's required checks at %s (usually ten to twenty minutes; giving up after %.0f minutes)",
            top.number,
            top.at[:12],
            max(0.0, deadline - self.wait.clock()) / 60,
        )
        seen = _settled(f"#{top.number}'s required checks", required, deadline, self.wait)
        red = [c for c in seen if c.bucket in RED]
        if red:
            raise Stopped(
                f"#{top.number}'s required checks at {top.at}: {', '.join(f'{c.name} {c.bucket}' for c in red)}"
            )

    def _previews(self, stack: Sequence[_Member], deadline: float) -> tuple[str, ...]:
        """Wait for the top's stack previews to finish, and name each red one the operator's word goes past.

        A red one stands for every member, so it stops the train unless the
        word given with each of them names it. A skipped preview, the job
        standing down where no stack is touched, passes. preview.yml reports a
        preview check on every pull request, the skipped job included, so a
        head that reports none yet is waited on rather than read as passing.
        """
        top = stack[-1]
        log.info(
            "waiting for #%d's stack previews at %s, the checks named `preview` or `preview (<stack>)` (usually "
            'finished beside the required checks, a preview taking a few minutes; giving up after %.0f minutes)',
            top.number,
            top.at[:12],
            max(0.0, deadline - self.wait.clock()) / 60,
        )
        what = f"#{top.number}'s stack previews, the checks named `preview` or `preview (<stack>)`"
        seen = _settled(
            what,
            lambda: [c for c in self.forge.checks(top.number) if PREVIEW.fullmatch(c.name)],
            deadline,
            self.wait,
        )
        red = _red_previews(seen)
        unlicensed = [
            f'{_named(c, top.at)}, for #{member.number}' for member in stack for c in _unlicensed(red, member.asked)
        ]
        if unlicensed:
            raise Stopped(
                f"#{top.number}'s stack previews did not pass, and no operator's word names them: "
                f'{"; ".join(unlicensed)}. {_WAY}'
            )
        passed = tuple(_named(c, top.at) for c in red)
        for preview in passed:
            log.warning("past on the operator's word: %s", preview)
        return passed

    def _read_back(self, member: _Member) -> bool:
        """Whether the member's branch here is its reported change, read where this run has not, or where it moved."""
        if member.own is not None:
            return self._unmoved(member) or self._compare(member)
        try:
            self._find(member)
        except (Refused, Stopped) as exc:
            log.warning('#%d is left as it is: %s', member.number, exc)
            return False
        return True

    def _put_back(self) -> str:
        """Put each member that is astray on `main` alone, here and on the forge; say what landed, and where each is.

        One this run did not come to read is read first, since a run that was
        killed may have left it astray. One it moved here and never pushed
        goes back to where it stood, or with the member it is built on. A
        branch someone else moved is left as it is, here and there.
        """
        back: list[_Member] = []
        moved: list[_Member] = []
        trouble = ''
        try:
            if any((m.astray or m.own is None) and not m.landed for m in self.members):
                # What someone else pushed meanwhile moves the bookmark here, which is then compared.
                self._fetch()
            for member in self.members:
                if member.landed:
                    continue
                as_left = self.repository.fetched(member.branch) == member.at
                if not self._read_back(member):
                    moved.append(member)
                elif member.astray:
                    _ = self._place_alone(member)
                    if self.repository.fetched(member.branch) == member.at:
                        self._renew(member)
                    back.append(member)
                elif not as_left and member.own is not None and member.own.on != member.stood:
                    # One that was only carried along with the lower one stands on it still, and has moved nowhere.
                    lower = member.built_on
                    with_lower = lower is not None and (lower.landed or self._unmoved(lower))
                    _ = self._place(member, lower.at if lower is not None and with_lower else member.stood)
            self._send(back)
        except (ForgeError, Stopped) as exc:
            log.warning('putting the members back stopped: %s', exc)
            trouble = f'. Putting them back stopped, so a branch may still hold the commits of another: {exc}'
        landed = _numbers([m for m in self.members if m.landed])
        parts = [f'main holds {landed}' if landed else 'Nothing was merged']
        for member in self.members:
            if member.landed or (member.out is None and len(self.members) == 1):
                continue
            why = f' is left out, since it {member.out}, and' if member.out is not None else ''
            head = self.repository.fetched(member.branch)
            where = f'on the forge at {head}' if head is not None else 'without a branch on the forge'
            if member in back and not trouble:
                where = f'is put back by itself, {where}'
            elif member in moved:
                where = f'is left as it is, since its branch here is not the change reviewed, {where}'
            else:
                where = f'is {where}'
            parts.append(f'#{member.number}{why} {where}')
        self.said = '. '.join(parts) + trouble
        return self.said


# -- the command ---------------------------------------------------------------


@dataclass(frozen=True)
class _Landing:
    """A run of `land`: what each step of it works on, and as whom."""

    forge: TrainForge
    repository: Repository
    session: str
    built: products.Products

    def check(self, asked: Sequence[Asked]) -> list[Checked]:
        """Each pull request as it passed its check; `Refused` with every refusal of them all."""
        beneath: dict[int, str] = {}
        passed: list[Checked] = []
        refusals: list[Refusal] = []
        for one in asked:
            checked = check(self.forge, self.repository, one, self.session, beneath)
            if checked.pull.state != MERGED:
                beneath[one.number] = one.reported
            passed.append(checked)
            # With several, a refusal says whose it is.
            refusals += [
                r if len(asked) == 1 else Refusal(r.precondition, f'#{one.number}: {r.detail}')
                for r in checked.refusals
            ]
        if refusals:
            raise Refused(refusals)
        return passed

    def standing(self, asked: Sequence[Asked]) -> list[Checked]:
        """Check each pull request, and close out those that merged already; the rest."""
        passed = self.check(asked)
        self.close_out([(checked, None) for checked in passed if checked.pull.state == MERGED])
        return [checked for checked in passed if checked.pull.state != MERGED]

    def close_out(self, merged: Sequence[tuple[Checked, tuple[str, ...] | None]], left: str = '') -> None:
        """Close each merged pull request out, one that stops leaving the others to go on; `Stopped` where any did.

        Beside each is the red previews its landing went past, None where
        another run landed it. `left` is a stop of the landing's, said with
        theirs.
        """
        stops = [left] if left else []
        for checked, passed in merged:
            try:
                self._close(checked, passed)
            except Stopped as exc:
                stops.append(str(exc))
        if stops:
            raise Stopped('. '.join(stops))

    def _close(self, checked: Checked, passed: tuple[str, ...] | None) -> None:
        one = checked.asked
        if passed is None:
            passed = self._passed_before(checked)
        waiver = Waiver(quote=one.word.quote, passed=passed) if one.word is not None and passed else None
        try:
            close_out(
                self.forge,
                self.repository,
                checked.pull,
                checked.dispatch.front,
                self.session,
                one,
                waiver,
                built=self.built,
            )
        except (ForgeError, OSError, PullUnreadable) as exc:
            raise Stopped(
                f'#{one.number} is merged, and its close-out stopped: {exc}. '
                f'`dispatch merge {one.arguments()}` finishes it, from any session'
            ) from exc
        log.info('#%d is merged, and its dispatch ended', one.number)

    def _passed_before(self, checked: Checked) -> tuple[str, ...]:
        """The red previews another run's landing went past, which the `end` record quotes the word for.

        `Stopped` where one is red that neither the ready record's word nor
        one given here names. Once the `end` record is posted there is nothing
        to read them for.
        """
        one = checked.asked
        if not to_end(checked.dispatch):
            log.info('#%d is merged already, and its end record is posted', one.number)
            return ()
        judge = _judged_by(self.forge, checked.pull)
        log.info(
            '#%d is merged already; reading the stack previews it landed on, at the head of #%d', one.number, judge
        )
        head = self.forge.pull_request(judge).head
        red = _red_previews(self.forge.checks(judge))
        unlicensed = _unlicensed(red, one)
        if unlicensed:
            raise Stopped(
                f"#{one.number} is merged with stack previews that did not pass, and no operator's word names them: "
                f'{"; ".join(_named(c, head) for c in unlicensed)}. Its end record is not posted. {_WAY}'
            )
        return tuple(_named(c, head) for c in red)


def land(
    forge: TrainForge,
    repository: Repository,
    asked: Sequence[Asked],
    session: str,
    *,
    wait: Wait | None = None,
    built: products.Products,
) -> None:
    """Land each pull request at the head the agent that opened it reported, the bottom one first, and end each dispatch.

    `built` is where the close-out finds the directory of each dispatch it
    ends.

    A red stack preview of the top's goes past only on the operator's word
    given with every member (`ready.Word`), and each member's `end` record
    quotes the word beside it. One that merged already is closed out alone,
    whichever session landed it, by its ready record, once the previews it
    landed on are read. Raises `NoTrain` for pull requests
    that make no train, `Refused` with nothing changed but the turn's labels,
    which are off again, and `Stopped` where any did not land or was not closed
    out.
    """
    if len({one.number for one in asked}) != len(asked) or not 0 < len(asked) <= TRAIN:
        raise NoTrain(f'a train is one to {TRAIN} pull requests, each named once, and these are {len(asked)}')
    for place, one in enumerate(asked):
        for above in asked[place + 1 :]:
            if above.reported != one.reported and repository.contains(one.reported, above.reported):
                raise NoTrain(
                    f'#{one.number} is built on #{above.number}, which is named after it: the lower goes first'
                )
    wait = wait or Wait()
    landing = _Landing(forge, repository, session, built)
    waiting = landing.standing(asked)
    if not waiting:
        return
    # The top's label goes on first, since the turn is judged by the checks of the one in front.
    with turn.taken(forge, [checked.asked.number for checked in reversed(waiting)], wait) as held:
        if held.took:
            waiting = landing.standing([checked.asked for checked in waiting])
        members = [_Member(c.asked, c.pull, c.dispatch.front, c.head) for c in waiting]
        if not members:
            return
        train = _Train(forge, repository, session, wait, held, members)
        passed = train.land()
    landed = [
        (replace(checked, pull=replace(checked.pull, head=member.at)), passed)
        for checked, member in zip(waiting, members, strict=True)
        if member.landed
    ]
    landing.close_out(landed, train.said if len(landed) < len(members) else '')
