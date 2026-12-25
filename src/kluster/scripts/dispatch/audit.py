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

from . import ledger, products, record
from .brief import Role
from .forge import LEDGER, Forge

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
    #: Closed issues that carry a claim label. A dispatch live on one is missed
    #: by `ledger.claims`, and so by a claim's overlap check and the `gh pr
    #: create` hook, and by this audit's own reading of what is live.
    CLOSED_CLAIM = 'closed-claim'
    #: An issue whose record comments do not read.
    RECORD_UNREADABLE = 'record-unreadable'
    #: A claimed build with no open pull request that closes or refers to its
    #: issue: a dispatch still building, or one that died (dispatch.md §4.2).
    CLAIM_WITHOUT_PULL = 'claim-without-pull'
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
    #: `directory <path>`; every issue of a `CLOSED_CLAIM`, which is one finding.
    about: str
    detail: str

    def __str__(self) -> str:
        return f'{self.anomaly.value}: {self.about} {self.detail}'


def audit(forge: Forge, workspaces: Sequence[str], built: products.Products) -> list[Finding]:
    """Every anomaly on the ledger, its open pull requests, the `jj` workspaces named, and the dispatch directories.

    A directory under `built`'s root is named where no live dispatch names
    its workspace, and none is while some claimed issue's records do not
    read or its claim label stands with no live dispatch, since what is
    live is then unknown. The closed issues that carry a claim label are one
    finding and their records are not read, since a label left on when its
    issue closed stays there for good and each reading is a call to the forge.
    So the workspace and the directory of a dispatch live on one are named as
    those no live dispatch names.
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
    claimed = forge.issues(label=ledger.CLAIMED, closed=True)
    closed = sorted(issue.number for issue in claimed if not issue.open)
    if closed:
        findings.append(
            Finding(
                Anomaly.CLOSED_CLAIM,
                ', '.join(f'#{number}' for number in closed),
                f'closed and carrying `{ledger.CLAIMED}`: reopen one a dispatch is still at work on, with '
                f'`gh api -X PATCH repos/{LEDGER}/issues/<N> -f state=open`, and `dispatch abandon` the claim of '
                'any other. Their records are not read, so a workspace or a '
                'directory listed here as named by no live dispatch may belong to a dispatch live on one of them: '
                'read those issues before removing it',
            )
        )
    for number in sorted(issue.number for issue in claimed if issue.open):
        try:
            live = record.dispatches(number, forge.comments(number))
        except record.RecordUnreadable as exc:
            findings.append(Finding(Anomaly.RECORD_UNREADABLE, f'#{number}', str(exc)))
            unknown = True
            continue
        if not live:
            findings.append(Finding(Anomaly.CLAIM_WITHOUT_RECORD, f'#{number}', f'carries `{ledger.CLAIMED}`'))
            unknown = True
            continue
        named |= {d.name.workspace for d in live if d.name.workspace is not None}
        building = any(r.front is not None and r.front.role is Role.BUILDER for d in live for r in d.records)
        if building and number not in referenced:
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
