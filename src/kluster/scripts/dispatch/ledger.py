"""The ledger's labels and links, as dispatch.md §2 and §4 define them, and its live dispatches."""

from __future__ import annotations

import re
import shlex
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC

from . import record
from .brief import Role
from .forge import LEDGER, Forge, Issue, Posted

#: The claim of a dispatch (dispatch.md §2 rule 1).
CLAIMED = 'in-flight'
#: An issue the monitoring files, which carries neither `area/*` nor `kind/*`.
ALERT = 'alert'
#: The label families every task carries one of (dispatch.md §4).
AREA = 'area/'
KIND = 'kind/'
#: The family whose labels are the states of a decision (dispatch.md §4.1).
DECISION = 'decision/'

#: An issue that waits for a step only the operator can take.
OPERATOR = 'operator/action'
#: What an issue carries while its claim waits for the operator.
WAITS = frozenset({f'{DECISION}pending', OPERATOR})

#: What a dispatcher session's name is made of (dispatch.md §2.1), as a pattern.
SESSION = '[A-Za-z0-9_-]+'

#: A keyword that closes the ledger issue it names when the pull request
#: merges, as GitHub reads one: any of these words, in any case, with or
#: without a colon after it (GitHub's "Linking a pull request to an issue").
CLOSES = re.compile(rf'\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+{re.escape(LEDGER)}#(?P<number>\d+)\b', re.I)
#: The line that refers to a ledger issue the pull request does not close (dispatch.md §4).
REFERS = re.compile(rf'\bRefs\s+{re.escape(LEDGER)}#(?P<number>\d+)\b', re.I)
#: A design comment's first line (dispatch.md §4, roles.md §4): a heading whose text is `Design` and then `(`, `:` or
#: a dash, or the end of the line, as `# Design: …`, `## Design`, `## Design (round 2)` or `## Design — …`;
#: `## Design question` is none.
DESIGN_HEADING = re.compile(r'\A#{1,6}[ \t]+Design[ \t]*(?:[(:\-–—]|$)', re.M)


def missing(labels: Collection[str]) -> list[str]:
    """What a task lacks of an `area/*` label and a `kind/*` label."""
    return [
        f'a label from `{family}*`' for family in (AREA, KIND) if not any(label.startswith(family) for label in labels)
    ]


def references(body: str) -> frozenset[int]:
    """The ledger issues a pull request's description closes or refers to."""
    return frozenset(int(number) for pattern in (CLOSES, REFERS) for number in pattern.findall(body))


def claimed(issue: Issue) -> bool:
    return CLAIMED in issue.labels


def ending(issue: int, name: record.Name) -> str:
    """The command that ends the dispatch `name` of `issue` alone, whatever else is live on it."""
    return f'`dispatch abandon {issue} --dispatch {shlex.quote(str(name))}`'


def is_issue_design(dispatch: record.Dispatch) -> bool:
    """Whether `dispatch` is a design written on its issue, naming neither a `branch` nor a `pr`."""
    return dispatch.front.role is Role.DESIGN and dispatch.name.branch is None and dispatch.front.pr is None


def _is_design(body: str, session: str) -> bool:
    """Whether a comment opens with `DESIGN_HEADING`, or has it below a first line that names `session` (dispatch.md §4)."""
    first, _, rest = body.lstrip().partition('\n')
    opening = rest if first.strip() == f'**{session}**' else body
    return DESIGN_HEADING.match(opening.lstrip()) is not None


def design_posted(dispatch: record.Dispatch, thread: Sequence[Posted]) -> Posted | None:
    """The latest design comment (`_is_design`) that the account itself wrote in `thread` after `dispatch` was last claimed.

    None where none follows that claim, or where its record was read without its place.
    """
    claimed = dispatch.live.posted
    if claimed is None:
        return None
    return max(
        (
            comment
            for comment in thread
            if comment.id > claimed.id and comment.mine and _is_design(comment.body, dispatch.live.session)
        ),
        key=lambda comment: comment.id,
        default=None,
    )


def designs_left_live(issue: Issue, live: Sequence[record.Dispatch], thread: Sequence[Posted]) -> list[str]:
    """Those of `live` that are designs written on `issue` whose design comment stands in `thread`, each with what ends it.

    None on an issue that waits for the operator: a design may stay live until it is answered (dispatch.md §4).
    """
    if issue.labels & WAITS:
        return []
    return [
        f'{one.name}, of session {one.live.session}, has a design posted at {posted.at.astimezone(UTC):%Y-%m-%d %H:%M} '
        f'UTC: {ending(issue.number, one.name)} ends it'
        for one in live
        if is_issue_design(one) and (posted := design_posted(one, thread)) is not None
    ]


@dataclass(frozen=True)
class Claims:
    """The issues that carry the claim label, by what their records say."""

    #: Each issue, by its number.
    issues: dict[int, Issue]
    #: Each issue with its live dispatches; empty where its claim label stands with none.
    live: dict[int, tuple[record.Dispatch, ...]]
    #: Each issue whose records do not read, with why.
    unreadable: dict[int, record.RecordUnreadable]


def claims(forge: Forge, *, closed: bool = False) -> Claims:
    """Every open issue that carries the claim label, read; with `closed`, the closed ones too."""
    issues = {issue.number: issue for issue in forge.issues(label=CLAIMED, closed=closed)}
    live: dict[int, tuple[record.Dispatch, ...]] = {}
    unreadable: dict[int, record.RecordUnreadable] = {}
    for number in sorted(issues):
        try:
            live[number] = record.dispatches(number, forge.thread(number))
        except record.RecordUnreadable as exc:
            unreadable[number] = exc
    return Claims(issues=issues, live=live, unreadable=unreadable)
