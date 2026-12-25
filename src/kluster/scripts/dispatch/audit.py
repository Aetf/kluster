"""`dispatch audit`: the ledger's anomalies, listed for the dispatcher to act on.

It changes nothing, on the forge or on disk. What it lists is `Anomaly`'s;
each finding names the issue, pull request, workspace or dispatch directory
it is about.
"""

from __future__ import annotations

import enum
import logging
from collections.abc import Sequence
from dataclasses import dataclass

from . import ledger, products, ready, record
from .brief import Role
from .forge import LEDGER, MERGED, Comment, PullForge

log = logging.getLogger(__name__)

#: The workspace every repository has, which no dispatch creates.
PRIMARY_WORKSPACE = 'default'


class Anomaly(enum.StrEnum):
    """A kind of finding."""

    #: An open issue, not an alert, lacking an `area/*` or `kind/*` label or a
    #: milestone (dispatch.md §4).
    UNLABELED = 'unlabeled'
    #: An issue carrying a claim label and no live dispatch, whose holder nothing names.
    CLAIM_WITHOUT_RECORD = 'claim-without-record'
    #: A closed issue that carries a claim label with no close-out owed on it.
    #: A dispatch live on one is missed by `ledger.claims`, and so by a claim's
    #: overlap check and the `gh pr create` hook.
    CLOSED_CLAIM = 'closed-claim'
    #: An issue whose record comments do not read.
    RECORD_UNREADABLE = 'record-unreadable'
    #: A claimed build with no open pull request that closes or refers to its
    #: issue: a dispatch still building, or one that died (dispatch.md §4.2).
    CLAIM_WITHOUT_PULL = 'claim-without-pull'
    #: A merged pull request whose close-out is not done: its issue holds a
    #: ready record of it and still carries the claim label, which comes off
    #: last (dispatch.md §2.1).
    CLOSE_OUT_OWED = 'close-out-owed'
    #: A live dispatch made on the operator's word, past a gate.
    OPERATOR_WORD = 'operator-word'
    #: An open pull request, not a bot's, that names no ledger issue (dispatch.md §4).
    PULL_WITHOUT_ISSUE = 'pull-without-issue'
    #: An issue in two states of a decision at once (dispatch.md §4.1).
    TWO_DECISIONS = 'two-decisions'
    #: A `jj` workspace no live dispatch names (dispatch.md §1.2).
    WORKSPACE_WITHOUT_RECORD = 'workspace-without-record'
    #: A dispatch's directory off its checkout that no live dispatch names (dispatch.md §1.2).
    DIRECTORY_WITHOUT_RECORD = 'directory-without-record'


@dataclass(frozen=True)
class Finding:
    anomaly: Anomaly
    #: The issue, pull request, workspace or dispatch directory: `#N`, `pull request #N`, `workspace <name>`,
    #: `directory <path>`; the pull request of a `CLOSE_OUT_OWED` with its issue.
    about: str
    detail: str

    def __str__(self) -> str:
        return f'{self.anomaly.value}: {self.about} {self.detail}'


def _owed(forge: PullForge, number: int, comments: Sequence[Comment], live: Sequence[record.Dispatch]) -> list[Finding]:
    """The merged pull requests of the claimed issue `number` whose close-out is not done, by its ready records.

    The claim label is the last thing a close-out takes off, and it stays on
    under the issue's other dispatches. So one is owed where a dispatch of the
    pull request is live; or none on the issue is, and then it is the latest
    one's.
    """
    latest: dict[int, ready.Ready] = {}
    for comment in reversed(comments):
        found = ready.parse(number, comment)
        if found is not None:
            _ = latest.setdefault(found.pull, found)
    merged = [(stands, pull) for stands in latest.values() if (pull := forge.pull_request(stands.pull)).state == MERGED]
    if live:
        merged = [
            (stands, pull)
            for stands, pull in merged
            if any(d.name.branch == pull.branch or d.front.pr == pull.number for d in live)
        ]
    else:
        merged = merged[:1]
    return [
        Finding(
            Anomaly.CLOSE_OUT_OWED,
            f'pull request #{stands.pull}, of #{number},',
            f'has merged and its close-out is not done: `dispatch merge {stands.pull} {stands.head}` finishes it, from '
            'any session, unless the merge that landed it still runs',
        )
        for stands, _ in merged
    ]


def audit(forge: PullForge, workspaces: Sequence[str], built: products.Products) -> list[Finding]:
    """Every anomaly on the ledger, its open pull requests, the `jj` workspaces named, and the dispatch directories.

    A directory under `built`'s root is named where no live dispatch names
    its workspace, and none is while some claimed issue's records do not
    read or its claim label stands with no live dispatch, since what is
    live is then unknown. A closed issue that carries the label is read as an
    open one is: a merge closes the issue before its close-out has ended the
    dispatch.
    """
    findings: list[Finding] = []
    log.info('reading the open issues')
    for issue in forge.issues():
        if ledger.ALERT not in issue.labels:
            findings += [
                Finding(Anomaly.UNLABELED, f'#{issue.number}', f'lacks {lack}')
                for lack in ledger.missing(issue.labels, issue.milestone)
            ]
        decisions = sorted(label for label in issue.labels if label.startswith(ledger.DECISION))
        if len(decisions) > 1:
            findings.append(Finding(Anomaly.TWO_DECISIONS, f'#{issue.number}', f'carries {", ".join(decisions)}'))
    log.info('reading the open pull requests')
    pulls = forge.pulls()
    referenced = frozenset(number for pull in pulls for number in ledger.references(pull.body))
    findings += [
        Finding(
            Anomaly.PULL_WITHOUT_ISSUE,
            f'pull request #{pull.number}',
            'names no ledger issue on a `Closes` or `Refs` line',
        )
        for pull in pulls
        if not pull.by_bot and not ledger.references(pull.body)
    ]
    log.info('reading the records of every claimed issue')
    named: set[str] = set()
    unknown = False
    for issue in sorted(forge.issues(label=ledger.CLAIMED, closed=True), key=lambda issue: issue.number):
        number, comments = issue.number, forge.comments(issue.number)
        try:
            live = record.dispatches(number, comments)
            owed = _owed(forge, number, comments, live)
        except record.RecordUnreadable as exc:
            findings.append(Finding(Anomaly.RECORD_UNREADABLE, f'#{number}', str(exc)))
            unknown = True
            continue
        if not live:
            unknown = True
        named |= {d.name.workspace for d in live if d.name.workspace is not None}
        building = any(r.front is not None and r.front.role is Role.BUILDER for d in live for r in d.records)
        if owed:
            findings += owed
        elif not issue.open:
            findings.append(
                Finding(
                    Anomaly.CLOSED_CLAIM,
                    f'#{number}',
                    f'is closed and carries `{ledger.CLAIMED}`: `dispatch merge` closes out a pull request of it that '
                    'was merged by hand, and `dispatch abandon` ends any other claim; where a dispatch is still at '
                    f'work on it, `gh api -X PATCH repos/{LEDGER}/issues/{number} -f state=open` reopens it',
                )
            )
        elif not live:
            findings.append(Finding(Anomaly.CLAIM_WITHOUT_RECORD, f'#{number}', f'carries `{ledger.CLAIMED}`'))
        elif building and number not in referenced:
            findings.append(Finding(Anomaly.CLAIM_WITHOUT_PULL, f'#{number}', 'is claimed for a build'))
        findings += [
            Finding(Anomaly.OPERATOR_WORD, f'#{number}', f'past {"; ".join(r.waiver.passed)}: {r.waiver.quote!r}')
            for d in live
            for r in d.records
            if r.waiver is not None
        ]
    findings += [
        Finding(Anomaly.WORKSPACE_WITHOUT_RECORD, f'workspace {name}', 'is named by no live dispatch')
        for name in workspaces
        if name != PRIMARY_WORKSPACE and name not in named
    ]
    if unknown:
        log.warning(
            'not judging the directories under %s: a claimed issue has records that do not read, or no live dispatch',
            built.root,
        )
        return findings
    log.info('reading the dispatch directories under %s', built.root)
    findings += [
        Finding(
            Anomaly.DIRECTORY_WITHOUT_RECORD,
            f'directory {directory}',
            f'is named by no live dispatch; `{built.by_hand(directory)}` removes it',
        )
        for directory in built.found()
        if directory.name not in named
    ]
    return findings
