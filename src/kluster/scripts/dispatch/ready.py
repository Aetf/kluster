"""The ready record: what a landing of a pull request has to know and cannot read elsewhere on the forge.

A ready record is a comment on the ledger issue of the dispatch, or, for a bump,
which has none, on the pull request itself (`merge.Thread`). Its first line is
`HEADING`, then come lines for a person, then the `json` block a program reads,
in the form a dispatch record has (`record.carried`). It is no dispatch record:
`record` passes over it, and it neither starts nor ends a dispatch.

It names the pull request, the head its review read, and, where it is built
on another, that one and the commit its own commits begin after; what remains
of the issue, where the merge leaves that open; and the operator's word, with
the stack previews or the step of `physical` it covers. **It authorizes** an
exact rebase of those commits (`merge.Repository.rebuild`) and the push of it,
the move of `main` to the result, and the close-out, and nothing else: no
change of a line, no resolving of a conflict, and the end of no other dispatch.

**The latest record of a pull request counts** (`latest`). It is void once the
pull request's head is neither the reviewed one nor an exact rebase of it, or
once the dispatch has ended or gone to another session, which is for its
reader to compare. A lander that leaves the pull request out answers the
record where it stands (`left_out`), once for each (`answered`).

Every session writes as one account, so a record is data that another session
wrote (dispatch.md §2.1). Its commits are read as full ids and its texts as
texts: they are posted, and never run.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from .forge import CODE, Comment
from .record import RecordUnreadable, carried, fenced

#: The first line of every ready record.
HEADING = '**Ready record**'

#: The shape of the block this module writes. A reader refuses a newer one, and passes over a field it does not know.
VERSION = 1

#: A full commit SHA.
FULL_SHA = re.compile(r'[0-9a-f]{40}')


@dataclass(frozen=True)
class Word:
    """The operator's word, quoted whole, and what it covers.

    That is stack previews, by their check names, which it licenses a merge
    past, or a resource step of `physical`, whose approval it is given ahead
    of. A red preview it does not name stops the merge as it would with no
    word.
    """

    quote: str
    past: frozenset[str] = frozenset()
    #: What a preview of `physical` showed of the step, which no pull request previews (ci.md §3).
    step: str | None = None


@dataclass(frozen=True)
class Ready:
    """One ready record."""

    #: The `DISPATCH_SESSION` of the dispatcher that posted it, which held the dispatch where there is one.
    session: str
    pull: int
    #: The full SHA of the head the review read.
    head: str
    #: The head of the pull request it is built on, after which its own commits begin; None where it is built on none.
    start: str | None = None
    #: The number of that pull request.
    on: int | None = None
    #: What is left of the issue; None where the merge closes it.
    remains: str | None = None
    word: Word | None = None

    def render(self) -> str:
        data: dict[str, object] = {
            'version': VERSION,
            'session': self.session,
            'pull': self.pull,
            'head': self.head,
            'start': self.start,
            'on': self.on,
            'remains': self.remains,
        }
        built = f', built on {CODE}#{self.on} at `{self.start}`' if self.start is not None else ''
        lines = [
            HEADING,
            '',
            f'{CODE}#{self.pull} is ready to land at its reviewed head `{self.head}`{built}, by dispatcher session '
            f'`{self.session}`.',
        ]
        if self.remains is not None:
            lines += ['', f'It leaves this issue open: {self.remains}']
        if self.word is not None:
            past = sorted(self.word.past)
            data['word'] = {'quote': self.word.quote, 'past': past, 'step': self.word.step}
            covered = ', '.join(f'`{check}`' for check in past) or 'no preview'
            if self.word.step is not None:
                lines += ['', f'Its deploy makes a resource step of `physical`: {self.word.step}']
            lines += [
                '',
                f"**On the operator's word**, which goes past {covered} where it is red"
                f'{" and covers that step" if self.word.step is not None else ""}:',
                '',
                *(f'> {line}' for line in self.word.quote.splitlines()),
            ]
        return '\n'.join([*lines, '', fenced(data)])


def _commit(value: object) -> str:
    if not isinstance(value, str) or FULL_SHA.fullmatch(value) is None:
        raise ValueError(f'{value!r} is not a full commit id')
    return value


def _word(raw: dict[str, Any]) -> Word:
    step = raw.get('step')
    return Word(str(raw['quote']), frozenset(map(str, raw['past'])), str(step) if step is not None else None)


def parse(issue: int, comment: Comment) -> Ready | None:
    """The ready record `comment` on `issue` is; None for a comment that is not one. Raises `RecordUnreadable`."""
    data = carried(issue, comment, HEADING, VERSION)
    if data is None:
        return None
    try:
        word = cast(dict[str, Any] | None, data.get('word'))
        start, on, remains = data.get('start'), data.get('on'), data.get('remains')
        return Ready(
            session=str(data['session']),
            pull=int(data['pull']),
            head=_commit(data['head']),
            start=_commit(start) if start is not None else None,
            on=int(on) if on is not None else None,
            remains=str(remains) if remains is not None else None,
            word=_word(word) if word is not None else None,
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise RecordUnreadable(f'#{issue}: a ready record whose block does not read: {exc}') from exc


def latest(issue: int, comments: Sequence[Comment], pull: int) -> Ready | None:
    """The latest ready record of pull request `pull` among the comments of `issue`, given oldest first; None for none.

    `issue` is the number of what they stand on, a pull request's among them.

    Raises `RecordUnreadable` where one posted after it does not read, since
    nothing then says which pull request that one is of.
    """
    for comment in reversed(comments):
        found = parse(issue, comment)
        if found is not None and found.pull == pull:
            return found
    return None


def _answers(pull: int) -> str:
    """The first line of each comment that leaves pull request `pull` out of the queue."""
    return f'**Left out of the queue**: {CODE}#{pull}'


def left_out(pull: int, why: str) -> str:
    """The comment that leaves pull request `pull` out of the queue."""
    return (
        f'{_answers(pull)}\n\n{why}\n\nIt waits for `main` no longer. Once that is mended, and a review names its head, '
        f'`dispatch merge {pull} <reviewed head> --queue` queues it again.'
    )


def answered(issue: int, comments: Sequence[Comment], pull: int) -> bool:
    """Whether pull request `pull` was left out of the queue since its latest ready record was posted."""
    for comment in reversed(comments):
        if comment.mine and comment.body.startswith(f'{_answers(pull)}\n'):
            return True
        found = parse(issue, comment)
        if found is not None and found.pull == pull:
            return False
    return False
