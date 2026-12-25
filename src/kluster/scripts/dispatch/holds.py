"""What holds a pull request in the queue at `main`, and `dispatch hold`, which holds them all.

`Holds` is the table: a method for each row (`Holds.on` lists them), which
says why the row holds a member of the queue, in words that say what ends it,
or None. A member that is held keeps its place, and the train goes without it.
All of it is read off the forge in one go, right before a train is built and
again right before `main` moves (`train`).

**`hold` puts `BLOCKS_MAIN` on an issue**, and nothing lands then but a pull
request whose description names that issue, or the repair of a failed deploy.
What lands under the label lands by itself, and only once the deploy chain is
at rest (`Holds.by_itself`), so its deploy carries nothing else, and what is
read live after it is read of that change alone.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from kluster import conventions

from . import ledger, merge
from .claim import Precondition, Refusal, Refused
from .forge import LEDGER, Forge, Issue, PullRequest
from .prcheck import Dispatched
from .ready import Ready

log = logging.getLogger(__name__)

#: The label of the issue that holds `main`.
BLOCKS_MAIN = conventions.forge.BLOCKS_MAIN.name


@dataclass(frozen=True, eq=False)
class Member:
    """An open pull request of the queue that may land by its record."""

    pull: PullRequest
    #: The dispatch it lands under; None for a bump, which has none (`merge.opener`).
    dispatch: Dispatched | None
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

    @property
    def names(self) -> frozenset[int]:
        """The ledger issues its description closes or refers to: none for a bump, whose description is a stranger's text."""
        return ledger.references(self.pull.body) if self.dispatch is not None else frozenset()

    @property
    def issue(self) -> int | None:
        """The issue of its dispatch."""
        return self.dispatch.issue.number if self.dispatch is not None else None


@dataclass(frozen=True)
class Holds:
    """What holds pull requests, as the forge had it at one moment."""

    #: The deploy chain's alert issue, while it holds (`deploy.Chain.alert`).
    alert: Issue | None
    #: The open issues that carry `BLOCKS_MAIN`.
    blocking: tuple[Issue, ...]
    #: The open issues that block each member's own, by the member's number.
    blockers: Mapping[int, tuple[Issue, ...]]

    def on(self, member: Member, below: Collection[Member]) -> str | None:
        """What `member` waits for before it may land above `below`; None where nothing holds it."""
        rows = (self._blocked, self._built_on, self._failed_deploy, self._held_main)
        return '; '.join(why for row in rows if (why := row(member, below)) is not None) or None

    def by_itself(self, member: Member) -> bool:
        """Whether `member` lands under `BLOCKS_MAIN`: in no train, and on a deploy chain at rest."""
        return any(issue.number in member.names for issue in self.blocking)

    def fit(self, train: Sequence[Member]) -> bool:
        """Whether the members of `train`, the bottom one first, may land together."""
        if len(train) > 1 and any(map(self.by_itself, train)):
            return False
        return all(self.on(member, train[:place]) is None for place, member in enumerate(train))

    def _blocked(self, member: Member, below: Collection[Member]) -> str | None:
        """An open issue that blocks the member's own, unless the merge of one below it closes that."""
        closed = {(LEDGER, number) for one in below for number in merge.closing(one.pull, one.dispatch)}
        left = [_named(i) for i in self.blockers.get(member.number, ()) if (i.repository, i.number) not in closed]
        if not left:
            return None
        return f'waits for {" and ".join(left)}, which blocks its issue #{member.issue}: it lands once that is closed'

    def _built_on(self, member: Member, below: Collection[Member]) -> str | None:
        """The pull request it is built on, unless that one is below it, at the head it was built on."""
        if member.lower is None or any(
            (one.number, one.stands.head) == (member.lower, member.stands.start) for one in below
        ):
            return None
        return f'waits for #{member.lower}, which it is built on'

    def _failed_deploy(self, member: Member, below: Collection[Member]) -> str | None:
        """The deploy chain's alert issue, unless the member is its repair."""
        if self.alert is None or self.alert.number in member.names:
            return None
        return (
            f'waits for the repair of the failed deploy, {_named(self.alert)}: it lands once the newest commit is '
            'deployed, and ci.md §3.4 says how the failure is repaired'
        )

    def _held_main(self, member: Member, below: Collection[Member]) -> str | None:
        """An issue that holds `main`, unless the member names it, or is the repair of a failed deploy."""
        if self.alert is not None and self.alert.number in member.names:
            return None
        left = [issue for issue in self.blocking if issue.number not in member.names]
        if not left:
            return None
        lifts = ' and '.join(f'`dispatch hold {issue.number} --lift`' for issue in left)
        return f'waits for {" and ".join(map(_named, left))}, which holds `main` and says why: {lifts} ends that'


def _named(issue: Issue) -> str:
    return f'{issue.repository if issue.repository != LEDGER else ""}#{issue.number} ({issue.title})'


def blocking(forge: Forge) -> tuple[Issue, ...]:
    """The open issues that hold `main`."""
    return tuple(forge.issues(label=BLOCKS_MAIN))


def hold(forge: Forge, number: int, why: str, session: str) -> None:
    """Hold `main` for issue `number`: the reason on the issue, then the label. Raises `Refused`."""
    if not why.strip():
        raise Refused([Refusal(Precondition.REASON, 'say why: every other session reads it on the issue')])
    if not forge.issue(number).open:
        raise Refused([Refusal(Precondition.ISSUE_CLOSED, f'#{number} is closed, and holds nothing')])
    others = [issue for issue in blocking(forge) if issue.number != number]
    if others:
        names = ' and '.join(map(_named, others))
        raise Refused([Refusal(Precondition.MAIN_HELD, f'`main` is held by {names} already')])
    log.info('saying on #%d why it holds `main`', number)
    forge.comment(
        number,
        f'**This issue holds `main`**, by dispatcher session `{session}`: {why}\n\nNothing lands but a pull request '
        'whose description names this issue, each by itself, and the repair of a failed deploy. '
        f'`dispatch hold {number} --lift` lifts it, from any session that sees that the reason is over.',
    )
    forge.relabel(number, add=[BLOCKS_MAIN])


def lift(forge: Forge, number: int, why: str | None, session: str) -> None:
    """Hold `main` for issue `number` no longer: who lifts it on the issue, with `why`, then the label off."""
    if BLOCKS_MAIN not in forge.issue(number).labels:
        raise Refused([Refusal(Precondition.NOT_HELD, f'#{number} does not hold `main`')])
    log.info('lifting the hold of #%d on `main`', number)
    forge.comment(
        number, f'**This issue holds `main` no longer**, by dispatcher session `{session}`{f": {why}" if why else "."}'
    )
    forge.relabel(number, remove=[BLOCKS_MAIN])
