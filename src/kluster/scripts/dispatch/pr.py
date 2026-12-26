"""`dispatch pr`: open and edit pull requests of the code repository over REST.

`open_pull` opens a pull request from a branch into `MAIN`, and `edit_pull`
updates an open pull request's title or description, both returning the pull
request URL. Before any write, each holds the request to its live dispatch: a
single unambiguous builder or design dispatch for the branch or pull request,
the RFC slice title prefix where the dispatch carries one, and the §1.1
description form (`prbody.lint`).

This module imports only the lightweight dispatch core and never `gates/`,
`anthropic`, or `status`.
"""

from __future__ import annotations

import logging
from typing import Protocol

from kluster.lib import Refused

from . import brief, ledger, prbody, prcheck, record
from .forge import MAIN, Forge, PullForge

log = logging.getLogger(__name__)


class PullWriteForge(PullForge, Protocol):
    """The forge, with opening and editing a pull request of the code repository."""

    def open_pull(self, *, head: str, title: str, body: str, base: str = MAIN) -> str: ...

    def edit_pull(self, number: int, *, title: str | None = None, body: str | None = None) -> str: ...


def _title_problems(title: str, rfc: str | None) -> list[str]:
    if not title.strip():
        return ['the pull request title is blank']
    if rfc is not None and not title.startswith(f'{rfc}:'):
        return [f'the title does not lead with `{rfc}:`']
    return []


def branch_dispatch(forge: Forge, branch: str) -> brief.FrontMatter:
    """The front matter of the live opening dispatch for `branch`.

    Refuses blank branches, `MAIN`, `owner:branch` qualifiers, missing or
    ambiguous dispatches, and records that say nothing of `closes`. Several
    live builder dispatches on one issue naming `branch` represent one piece of
    work dispatched again, and the latest speaks for them; a design beside any
    other live opening dispatch on the same issue, or live dispatches of
    several issues naming `branch`, is ambiguous and refused.
    """
    if not branch.strip():
        raise Refused('the branch name is blank')
    if branch == MAIN:
        raise Refused(f'a pull request cannot open from `{MAIN}`')
    if ':' in branch:
        raise Refused(f'branch {branch!r} carries `:`; pass the branch name alone')
    log.info('reading every live dispatch for the record of %s', branch)
    claims = ledger.claims(forge)
    by_issue: dict[int, list[tuple[record.Dispatch, brief.FrontMatter]]] = {}
    for number, found in claims.live.items():
        matched = [
            (dispatch, front)
            for dispatch in found
            if dispatch.name.branch == branch and (front := prcheck.opening(dispatch)) is not None
        ]
        if matched:
            by_issue[number] = matched
    if len(by_issue) > 1:
        issues = ', '.join(f'#{n}' for n in sorted(by_issue))
        raise Refused(f'the live dispatches of {issues} all name branch {branch}')
    if not by_issue:
        unread = f' (the records of {", ".join(f"#{n}" for n in sorted(claims.unreadable))} do not read)'
        raise Refused(
            f'no live dispatch record names branch {branch}'
            + (unread if claims.unreadable else '')
            + ': the work is claimed with `dispatch claim` before its pull request opens'
        )
    issue_number, matches = next(iter(by_issue.items()))
    if len(matches) > 1 and any(front.role is brief.Role.DESIGN for _, front in matches):
        names = '; '.join(str(dispatch.name) for dispatch, _ in matches)
        raise Refused(
            f"nothing says which dispatch on #{issue_number} owns branch {branch}: these dispatches' records "
            f'all name it: {names}. End each live one that does not with '
            '`dispatch abandon <issue> --dispatch <workspace>`'
        )
    _, front = matches[-1]
    if front.closes is None:
        raise Refused(f'the record of #{issue_number} for branch {branch} says nothing of `closes`')
    return front


def check_open(forge: Forge, *, branch: str, body: str, title: str | None = None) -> brief.FrontMatter:
    """Validate opening a pull request on `branch`, returning its dispatch's front matter.

    Raises `Refused` with every problem across `title` (when provided) and
    `body` (`prbody.lint`) after resolving `branch_dispatch`.
    """
    front = branch_dispatch(forge, branch)
    assert front.closes is not None, 'branch_dispatch refuses a record with no `closes`'
    problems: list[str] = []
    if title is not None:
        problems += _title_problems(title, front.rfc)
    problems += prbody.lint(body, issue=front.issue, closes=front.closes)
    if problems:
        raise Refused('; '.join(problems))
    return front


def open_pull(forge: PullWriteForge, *, head: str, title: str, body: str) -> str:
    """Open a pull request from `head` into `MAIN` after validating it; its URL."""
    _ = check_open(forge, branch=head, body=body, title=title)
    log.info('opening pull request from %s into %s', head, MAIN)
    return forge.open_pull(head=head, base=MAIN, title=title, body=body)


def edit_pull(forge: PullWriteForge, number: int, *, title: str | None = None, body: str | None = None) -> str:
    """Update an open pull request's `title` and/or `body` after validating against its dispatch; its URL."""
    if title is None and body is None:
        raise Refused('nothing to update: pass `--title` or `--body-file`')
    log.info('reading #%d', number)
    pull = forge.pull_request(number)
    if pull.state != 'OPEN':
        raise Refused(f'#{number} is {pull.state}, not OPEN')
    dispatched = prcheck.dispatched(forge, pull)
    problems: list[str] = []
    if title is not None:
        problems += _title_problems(title, dispatched.front.rfc)
    if body is not None:
        if dispatched.front.closes is None:
            problems.append(f'the record of #{dispatched.issue.number} says nothing of `closes`')
        else:
            problems += prbody.lint(body, issue=dispatched.issue.number, closes=dispatched.front.closes)
    if problems:
        raise Refused('; '.join(problems))
    log.info('updating #%d', number)
    return forge.edit_pull(number, title=title, body=body)
