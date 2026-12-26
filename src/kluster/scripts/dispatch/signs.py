"""Which session a comment is from, and when a session last gave a sign of itself (dispatch.md §2.1).

Every session writes as one account, so what names a session is the comment's
own words, which prove nothing: a session that is gone can be made to look
alive, and none that is alive can be made to look gone.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from . import ledger, ready, record
from .forge import CODE, LEDGER, Comment, Issue, Posted, PullForge, Relabeled

log = logging.getLogger(__name__)

#: A comment's first line, where it says who it is from: a message on the channel, and what a session writes elsewhere.
FIRST = re.compile(rf'\*\*(?P<by>{ledger.SESSION})(?: → (?P<to>{ledger.SESSION}))?\*\*')
#: The opening of a comment that a command of `dispatch` posts and names its session in.
_POSTED = re.compile(
    rf'(?:{re.escape(record.HEADING)}|{re.escape(ready.HEADING)}|\*\*This issue holds `main`(?: no longer)?\*\*)'
    rf'.*?by dispatcher session `(?P<by>{ledger.SESSION})`',
    re.S,
)
#: How long a session gives no sign before another may end its claim.
QUIET = timedelta(hours=24)


class SignsForge(PullForge, Protocol):
    """The forge, with what tells when somebody wrote what."""

    def posted(self, repository: str, since: datetime) -> list[Posted]:
        """The comments of `repository` written or edited at `since` or later, in the order they were written."""
        ...

    def relabeled(self, since: datetime) -> list[Relabeled]:
        """The labels that went on or off the ledger's issues at `since` or later, in that order."""
        ...


def address(comment: Comment) -> tuple[str | None, str | None]:
    """The session a comment says it is from, and the one its first line says it is to."""
    first = FIRST.fullmatch(comment.body.partition('\n')[0].strip())
    if first is not None:
        return first['by'], first['to']
    posted = _POSTED.match(comment.body)
    return (posted['by'] if posted is not None else None), None


@dataclass(frozen=True, order=True)
class Sign:
    """One thing that says a session was there."""

    at: datetime
    what: str

    def __str__(self) -> str:
        return f'{self.what}, at {self.at.astimezone(UTC):%Y-%m-%d %H:%M} UTC'


def waits(forge: SignsForge, issue: Issue, pulls: Collection[int]) -> str | None:
    """What a claim on `issue` waits for, with `pulls` its open pull requests; None where its session has the next step."""
    on = sorted(issue.labels & ledger.WAITS)
    if on:
        return f'#{issue.number} carries `{on[0]}`'
    queued = sorted(set(pulls) & set(forge.queued())) if pulls else []
    return f'#{queued[0]} is in the queue at `main`' if queued else None


def _said(comments: Iterable[Posted], session: str, here: Collection[tuple[str, int]]) -> list[Sign]:
    """The signs of `session` among `comments`: what is under its name, and what is under none on one of `here`."""
    return [
        Sign(comment.at, f'a comment, {comment.url}')
        for comment in comments
        if comment.mine
        and ((by := address(comment)[0]) == session or (by is None and (comment.repository, comment.number) in here))
    ]


def lately(comments: Iterable[Posted], number: int, session: str, now: datetime) -> bool:
    """Whether `comments` alone hold a sign of `session`, which holds issue `number`, within `QUIET`: `last` is no older."""
    return any(now - sign.at < QUIET for sign in _said(comments, session, {(LEDGER, number)}))


def last(
    forge: SignsForge, issue: Issue, session: str, branches: Collection[str], pulls: Collection[int], now: datetime
) -> Sign:
    """The last sign of `session`, which holds a claim on `issue`, whose record is one.

    That is the latest of: what it wrote under its name, on any issue or pull
    request; a comment of the account's that names no session, on the issue
    or on one of `pulls`; a push to one of `branches`; and a label by which
    the claim waits, going on or off. Of what it wrote elsewhere, what is
    older than `QUIET` is not looked for.
    """
    since = now - QUIET
    log.info('reading what session %s has written since %s UTC, and what stands on #%d', session, since, issue.number)
    here = {(LEDGER, issue.number), *((CODE, pull) for pull in pulls)}
    written = (*forge.thread(issue.number), *forge.posted(LEDGER, since), *forge.posted(CODE, since))
    found = _said(written, session, here)
    found += [Sign(move.at, f'a push to `{branch}`') for branch in branches for move in forge.updates(branch)]
    found += [
        Sign(change.at, f'`{change.label}` going {"on" if change.on else "off"}')
        for change in forge.relabeled(since)
        if change.number == issue.number and change.label in ledger.WAITS
    ]
    return max(found)
