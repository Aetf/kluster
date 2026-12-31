"""`dispatch status`: what a session holds, where each of it stands and the next command; then what nobody does.

It writes nothing, and it holds no rule of its own. Whether a head is reviewed,
what holds a pull request in the queue, whether a claim may be ended and what
a deploy waits for are asked of the modules whose commands go by the answer.
So what is said here is what those would do now.

**Every line names the command or the person that it waits for.** What a
session holds stands in the first part alone, so the second is what no session
may be at: a held pull request, a queue nobody lands, a close-out that is owed,
an issue that holds `main`, a deploy that failed or that waits at the approval,
a claim that may be taken, and what this machine has left of no live dispatch.
Where this checkout does not contain `main` on the forge, a line ahead of both
says so and names how to bring it up to date.
"""

from __future__ import annotations

import logging
import subprocess as sp
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from . import audit, claim, deploy, holds, ledger, merge, ready, record, signs
from .brief import Role
from .forge import CODE, LEDGER, MERGED, ForgeError, Gone, Issue, PullRequest, Wait, run_local
from .holds import Holds, Waiting
from .prcheck import PullUnreadable, dispatched
from .products import Products
from .record import Dispatch, RecordUnreadable

log = logging.getLogger(__name__)

#: How long the queue waits, with nothing landed and nothing held, before it is said that nobody lands it: the longest
#: that a landing waits for one run.
UNTENDED = timedelta(seconds=Wait().round)

#: How long one local `jj` or `git` call may take: a read of the store, never a snapshot or network call.
_LOCAL_TIMEOUT = 60


class StatusForge(signs.SignsForge, deploy.RunsForge, Protocol):
    """The forge, as much of it as this reads."""

    def main(self) -> str: ...


@dataclass(frozen=True)
class Status:
    """What a session is told, a line each."""

    #: The session that asks; None for one that gave no name.
    session: str | None
    held: tuple[str, ...]
    nobodys: tuple[str, ...]
    #: Warning when this checkout does not contain `main` on the forge; None when up to date or unchecked.
    stale: str | None = None

    def __str__(self) -> str:
        whose = f'Session {self.session}' if self.session is not None else 'A session with no name'
        if not self.held and not self.nobodys:
            body = [f'{whose} holds nothing, and nothing waits for anybody.']
        else:
            body = [f'{whose} holds:' if self.held else f'{whose} holds nothing.', *(f'- {line}' for line in self.held)]
            if self.nobodys:
                body += ['These wait, perhaps with nobody at them:', *(f'- {line}' for line in self.nobodys)]
        return '\n'.join([self.stale, *body] if self.stale is not None else body)


def _at(moment: datetime | None) -> str:
    return f'{moment:%Y-%m-%d %H:%M} UTC' if moment is not None else 'a moment ago'


def _numbers(numbers: Iterable[int]) -> str:
    return ', '.join(f'#{number}' for number in numbers)


# -- the queue ----------------------------------------------------------------


@dataclass(frozen=True)
class _Queued:
    """A pull request of the queue."""

    pull: PullRequest
    #: When it went in; None where the forge does not list that yet.
    since: datetime | None
    #: What it waits for before it may land; None where nothing holds it.
    why: str | None

    @property
    def owed(self) -> bool:
        """Whether it has landed, and what is owed is its close-out."""
        return self.pull.state == MERGED


def _waiting(forge: StatusForge, pull: PullRequest) -> Waiting | str | None:
    """`pull` as what holds it is read by; what does not read, which keeps it in the queue; None where a landing leaves it out."""
    try:
        dispatch = merge.opener(forge, pull)
        thread = merge.Thread.of(pull, dispatch)
        stands = ready.latest(thread.number, thread.comments(forge), pull.number)
    except RecordUnreadable as exc:
        return f'waits for a record to be mended: {exc}'
    except PullUnreadable:
        return None
    return Waiting(pull, dispatch, stands, holds.lower(forge, stands)) if stands is not None else None


def _queue(forge: StatusForge, alert: Issue | None, blocking: tuple[Issue, ...]) -> dict[int, _Queued]:
    """The queue in its order, by number, each with what holds it above the ones before it that nothing holds."""
    pulls = [forge.pull_request(number) for number in forge.queued()]
    read = {pull.number: _waiting(forge, pull) for pull in pulls if pull.state != MERGED}
    members = {number: found for number, found in read.items() if isinstance(found, Waiting)}
    hold = Holds(alert, blocking, {number: holds.blockers(forge, m.issue) for number, m in members.items()})
    free: list[Waiting] = []
    queue: dict[int, _Queued] = {}
    for pull in pulls:
        found = read.get(pull.number)
        why = hold.on(found, free) if isinstance(found, Waiting) else found
        if isinstance(found, Waiting) and why is None:
            free.append(found)
        queue[pull.number] = _Queued(pull, forge.queued_since(pull.number), why)
    return queue


# -- what the session holds ---------------------------------------------------


def _named(forge: StatusForge, held: Dispatch) -> PullRequest | None:
    """The pull request whose number the brief of `held` gives; None for one of another repository.

    A brief gives a number alone, so what tells one of `CODE` is that its description names the issue.
    """
    assert held.front.pr is not None
    try:
        pull = forge.pull_request(held.front.pr)
    except Gone:
        return None
    return pull if held.issue in ledger.references(pull.body) else None


def _opened(forge: StatusForge, held: Dispatch) -> PullRequest | None:
    """The pull request of `held`: the one its brief names, or the latest from its branch.

    A branch may have carried an earlier dispatch's, as `checkpoint-<stack>`
    does at every landing. So one found by its branch that is not open is
    passed over where it names another issue, or where a dispatch of that
    branch has ended on this one.
    """
    if held.front.pr is not None and (named := _named(forge, held)) is not None:
        return named
    numbers = forge.opened_from(held.name.branch) if held.name.branch is not None else []
    if not numbers:
        return None
    pull = forge.pull_request(numbers[0])
    if pull.state == 'OPEN':
        return pull
    ended = record.read(held.issue, forge.comments(held.issue)).ended
    earlier = held.issue not in ledger.references(pull.body) or any(d.name.branch == pull.branch for d in ended)
    return None if earlier else pull


def _review(forge: StatusForge, held: Dispatch, queue: Collection[int], end: str) -> str:
    """Where `held`, a review, stands."""
    pull = _named(forge, held)
    if pull is None:
        return (
            f"its brief's #{held.front.pr} is no pull request of {CODE} that names this issue: {end} ends the review "
            'once it stands where that one is'
        )
    of = f'the review of #{pull.number}'
    if pull.state == MERGED:
        return f'{of}, which has landed, ends with the close-out of that; where none is left to make, {end} ends it'
    if pull.state != 'OPEN':
        return f'{of}, which closed without a merge: {end} ends it'
    # A landing moves the branch to a commit that no review names.
    if pull.number in queue or merge.unreviewed(pull, None, pull.head) is None:
        return f'{of} has read its head, and ends with the merge'
    return f"{of} is its reviewer's, who reads the head {pull.head[:12]} and comments there"


def _design(forge: StatusForge, held: Dispatch, end: str) -> str:
    """Where `held`, an issue-only design, stands."""
    posted = ledger.design_posted(held, forge.thread(held.issue))
    if posted is not None:
        return f'a design was posted at {_at(posted.at.astimezone(UTC))} with its dispatch left live: {end} ends it'
    claimed = held.live.posted
    since = f', claimed {_at(claimed.at.astimezone(UTC))}' if claimed is not None else ''
    return f'at work on a design{since}: {end} ends it once it stands there'


def _stands(forge: StatusForge, held: Dispatch, issue: Issue, queue: Mapping[int, _Queued]) -> str:
    """Where `held`, on `issue`, stands, and the next command or whom it waits for."""
    front, name = held.front, held.name
    end = ledger.ending(held.issue, name)
    if front.role is Role.REVIEW:
        return _review(forge, held, queue, end)
    pull = _opened(forge, held)
    if pull is not None and pull.number in queue:
        return _in_queue(queue[pull.number])
    if not issue.open and (pull is None or pull.state != MERGED):
        return (
            f'its issue is closed: `gh api -X PATCH repos/{LEDGER}/issues/{issue.number} -f state=open` reopens it '
            f'where the work goes on, and {end} ends the dispatch where it does not'
        )
    operator = signs.waits(forge, issue, ())
    if operator is not None:
        return f'waits for the operator: {operator}'
    if pull is not None:
        return _pull(forge, held, pull, end)
    if name.branch is None:
        if front.role is Role.DESIGN:
            if front.pr is not None:
                return (
                    f"its brief's #{front.pr} is no pull request of {CODE} that names this issue: {end} ends it once "
                    'it stands where that one is'
                )
            return _design(forge, held, end)
        return (
            f'its brief names no `branch` to open a pull request from: {end} ends it, and the brief is then claimed '
            'with one added'
        )
    moves = forge.updates(name.branch)
    pushed = f'pushed last at {_at(moves[0].at)}' if moves else f'and {CODE} has no branch of that name'
    return (
        f'at work, {pushed}: `dispatch push {name.branch}` after each commit, and `dispatch pr open '
        f'--head {name.branch} --title <title> --body-file <file>` once it is done'
    )


def _in_queue(queued: _Queued) -> str:
    number = queued.pull.number
    if queued.owed:
        return f'#{number} has landed, and `dispatch land` finishes its close-out, from any session'
    if queued.why is not None:
        return f'#{number} is in the queue since {_at(queued.since)}, and {queued.why}'
    return (
        f'#{number} is in the queue since {_at(queued.since)}, and needs this session no more: any session lands it, '
        'with `dispatch land`'
    )


def _pull(forge: StatusForge, held: Dispatch, pull: PullRequest, end: str) -> str:
    """Where the pull request of `held` stands, which is not in the queue."""
    number, closes = pull.number, held.front.closes
    queueing = f'`dispatch merge {number} {pull.head} --queue{"" if closes else " --remains <what remains>"}`'
    if pull.state == MERGED:
        return f'#{number} has landed with its dispatch left live: {queueing} has the next landing close it out'
    unfit = merge.not_landing(pull)
    if unfit is not None:
        return f'{unfit}: mend that, or {end} ends the dispatch'
    try:
        dispatch = dispatched(forge, pull, on=held.issue)
    except (PullUnreadable, RecordUnreadable) as exc:
        return str(exc)
    if not dispatch.reviewed:
        return (
            f'#{number} is open, with no review dispatched: `dispatch gates {number}`, and then '
            f'`dispatch claim {held.issue} <brief>` with the brief of a review'
        )
    if merge.unreviewed(pull, dispatch, pull.head) is not None:
        return f'#{number} waits for its reviewer, whose comment has to name the head {pull.head[:12]}'
    if ready.answered(held.issue, forge.comments(held.issue), number):
        return (
            f'#{number} was left out of the queue, and the issue says why. Where the cause was outside the change, '
            f'{queueing} queues this head again. Otherwise push the fix, and have the new head reviewed'
        )
    once = 'its reviewer has closed the round (§3)' if held.front.session_builds else 'each of its findings is answered'
    return f'a review has read the head of #{number}: once {once}, {queueing}'


# -- what nobody does ---------------------------------------------------------


def _untended(forge: StatusForge, queue: Collection[_Queued], now: datetime) -> Iterator[str]:
    """The queue, where one that nothing holds has waited in it for `UNTENDED` and no session landed anything since."""
    free = [one for one in queue if not one.owed and one.why is None]
    since = min((one.since for one in free if one.since is not None), default=now)
    if now - since < UNTENDED:
        return
    landed = merge.last_landed(forge)
    if landed is None or now - landed >= UNTENDED:
        last = f'at {_at(landed)}' if landed is not None else 'longer ago than the forge lists'
        yield (
            f'{_numbers(one.pull.number for one in free)} may land, queued first at {_at(since)}, and a session last '
            f'moved `main` {last}: `dispatch land`, from a session that may move it'
        )


def _held_back(queue: Collection[_Queued], own: Collection[int]) -> Iterator[str]:
    """What the pull requests of other sessions wait for in the queue, those that wait for one thing on one line."""
    waiting: dict[str, list[_Queued]] = {}
    for one in queue:
        if one.why is not None and one.pull.number not in own:
            waiting.setdefault(one.why, []).append(one)
    for why, them in waiting.items():
        yield f'{", ".join(f"#{one.pull.number}, queued {_at(one.since)}," for one in them)} {why}'


def _claims(forge: StatusForge, claims: ledger.Claims, session: str | None, now: datetime) -> Iterator[str]:
    """The claims another session may end, and those that nothing says the holder of."""
    threads = [comment for number in claims.issues for comment in forge.thread(number)]
    for number, live in claims.live.items():
        if not live:
            yield f'#{number} carries `{ledger.CLAIMED}` and no live dispatch: `dispatch abandon {number}` ends that claim'
        for holder in sorted({d.live.session for d in live} - {session}):
            if signs.lately(threads, number, holder, now):
                continue
            issue = claims.issues[number]
            try:
                last = claim.quiet(forge, issue, [d for d in live if d.live.session == holder], now)
            except claim.Refused:
                continue
            goes_on = ', and a claim of your own goes on with it' if issue.open else ', whose issue is closed'
            yield (
                f'{issue} is held by session {holder}, whose last sign was {last}: `dispatch abandon {number}` ends '
                f'that claim{goes_on} (dispatch.md §2.1, "Taking over")'
            )
    for exc in claims.unreadable.values():
        yield f"{exc}: `dispatch abandon` ends that claim, on the operator's word"


def _left(claims: ledger.Claims, workspaces: Callable[[], Sequence[str]], built: Products) -> Iterator[str]:
    """What this machine has of no live dispatch; nothing while some claim leaves unknown what is live.

    Nor is anything said where `workspaces` fails, as in a checkout that is no `jj` repository: the rest of the answer
    is the forge's, and stands without it.
    """
    if claims.unreadable or not all(claims.live.values()):
        return
    try:
        listed = workspaces()
    except ForgeError as exc:
        log.warning('not saying what this machine has left: %s', exc)
        return
    live = {d.name.workspace for found in claims.live.values() for d in found if d.name.workspace is not None}
    strays, directories = audit.left(live, listed, built)
    if strays or directories:
        yield (
            f'{", ".join([*(f"the workspace {name}" for name in strays), *map(str, directories)])}: on this machine, and '
            "no live dispatch's: dispatch.md §1.2 says how each goes"
        )


# -- local checkout -----------------------------------------------------------


def _is_ancestor(command: Sequence[str], root: Path) -> bool:
    """Whether a `git merge-base --is-ancestor` invocation reports ancestry.

    Exit 0 means ancestor; 1 (not an ancestor) and 128 (commit absent from the
    local object store) both mean not contained. Any other exit, or a process
    that does not start or finish in time, raises `ForgeError`.
    """
    try:
        done = sp.run(list(command), cwd=root, capture_output=True, text=True, timeout=_LOCAL_TIMEOUT, check=False)
    except (OSError, sp.TimeoutExpired) as exc:
        raise ForgeError(f'`{" ".join(command)}` did not run: {exc}') from exc
    if done.returncode == 0:
        return True
    if done.returncode in (1, 128):
        return False
    raise ForgeError(f'`{" ".join(command)}` failed: {done.stderr.strip() or done.returncode}')


def contains(root: Path, commit: str) -> bool:
    """Whether the checkout at `root` contains `commit`, without snapshotting or writing.

    Reads `@-` through `jj --ignore-working-copy` where `.jj` exists, and `HEAD`
    through `git` otherwise. Raises `ForgeError` where `root` is neither or the
    tool cannot run.
    """
    if (root / '.jj').exists():
        parents = run_local(
            [
                'jj',
                '--ignore-working-copy',
                '--color=never',
                'log',
                '-r',
                '@-',
                '--no-graph',
                '-T',
                'commit_id ++ "\\n"',
            ],
            root,
            timeout=_LOCAL_TIMEOUT,
        ).split()
        if commit in parents:
            return True
        if not parents:
            return False
        store = run_local(
            ['jj', '--ignore-working-copy', '--color=never', 'git', 'root'], root, timeout=_LOCAL_TIMEOUT
        ).strip()
        return any(
            _is_ancestor(['git', '--git-dir', store, 'merge-base', '--is-ancestor', commit, parent], root)
            for parent in parents
        )
    head = run_local(['git', 'rev-parse', '--verify', 'HEAD'], root, timeout=_LOCAL_TIMEOUT).strip()
    if head == commit:
        return True
    return _is_ancestor(['git', 'merge-base', '--is-ancestor', commit, head], root)


def _stale(forge: StatusForge, contains_: Callable[[str], bool] | None, *, jj: bool) -> str | None:
    """Warning when this checkout is behind `main` on the forge; None when up to date, unchecked, or unreadable."""
    if contains_ is None:
        return None
    log.info('reading `main` on the forge')
    remote_main = forge.main()
    if not remote_main:
        return None
    try:
        up_to_date = contains_(remote_main)
    except ForgeError as exc:
        log.warning('not saying whether this checkout is behind `main`: %s', exc)
        return None
    if up_to_date:
        return None
    how = (
        '`jj git fetch && jj rebase -b @ -d main`'
        if jj
        else 'fetch and update to `main` before running dispatch commands'
    )
    return f'This checkout is behind `main` ({remote_main[:12]}): {how} (dispatch.md §1)'


def status(
    forge: StatusForge,
    session: str | None,
    now: datetime,
    workspaces: Callable[[], Sequence[str]],
    built: Products,
    contains: Callable[[str], bool] | None = None,
    *,
    jj: bool = True,
) -> Status:
    """What `session` holds, each dispatch a line, and what nobody does.

    `workspaces` lists this machine's `jj` workspaces, `built` is where its
    dispatches' directories are, and `contains`, where given, says whether this
    checkout contains a commit of `CODE`.
    """
    stale = _stale(forge, contains, jj=jj)
    log.info('reading the claims')
    # A closed issue may carry a live dispatch: a merge by hand closes it, and leaves the claim.
    claims = ledger.claims(forge, closed=True)
    log.info('reading what holds `main`, the deploy chain and the queue')
    raised, blocking, approval = deploy.alerts(forge), holds.blocking(forge), deploy.at_approval(forge)
    alert = raised[-1] if raised and deploy.recovered(forge) is None else None
    queue = _queue(forge, alert, blocking)
    mine = [d for live in claims.live.values() for d in live if d.live.session == session]
    log.info('reading where each dispatch stands')
    held = [f'#{d.issue}, {d.name}: {_stands(forge, d, claims.issues[d.issue], queue)}' for d in mine]
    branches = {d.name.branch for d in mine}
    own = {number for number, one in queue.items() if one.pull.branch in branches}

    nobodys: list[str] = []
    if alert is not None and not ledger.claimed(alert):
        nobodys.append(
            f'the deploy failed, and nothing lands but its repair: `dispatch claim {alert.number} <brief>` takes on '
            f'{alert} (ci.md §3.4)'
        )
    if approval is not None:
        nobodys.append(f"{approval.url} waits for the approval of `physical`, which is the operator's to give there")
    nobodys += [
        f'{issue} holds `main` {holds.reason(forge, issue)}. `dispatch hold {issue.number} --lift` ends that, from any '
        'session that sees that it is over'
        for issue in blocking
    ]
    owed = [number for number, one in queue.items() if one.owed and number not in own]
    if owed:
        nobodys.append(f'{_numbers(owed)} landed, with a close-out owed: `dispatch land` finishes it')
    nobodys += _untended(forge, queue.values(), now)
    nobodys += _held_back(queue.values(), own)
    log.info('reading when the holder of each other claim gave a sign last')
    nobodys += _claims(forge, claims, session, now)
    nobodys += _left(claims, workspaces, built)
    return Status(session, tuple(held), tuple(nobodys), stale)
