"""`dispatch audit`: the ledger's anomalies, listed for the dispatcher to act on.

It changes nothing, on the forge or on disk. What it lists is `Anomaly`'s;
each finding names the issue, pull request, workspace or dispatch directory
it is about.
"""

from __future__ import annotations

import enum
import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

from . import ledger, products, ready, record
from .brief import Role
from .forge import LEDGER, MERGED, QUEUE, Gone, Merge, PullForge
from .prcheck import openers

log = logging.getLogger(__name__)

#: The workspace every repository has, which no dispatch creates.
PRIMARY_WORKSPACE = 'default'


class Anomaly(enum.StrEnum):
    """A kind of finding."""

    #: An open issue, not an alert, lacking an `area/*` or `kind/*` label (dispatch.md §4).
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
    #: issue: one still building, or one that died, which the last push of its
    #: branch tells apart (dispatch.md §1.2, §4.2).
    CLAIM_WITHOUT_PULL = 'claim-without-pull'
    #: An issue-only design dispatch left live after a design comment was posted
    #: on its open issue, which is not waiting on the operator (dispatch.md §2.1).
    DESIGN_LEFT_LIVE = 'design-left-live'
    #: A merged pull request that carries `merge-ready` still, which comes off
    #: once its close-out is done (dispatch.md §2.1).
    CLOSE_OUT_OWED = 'close-out-owed'
    #: A merged pull request whose dispatch no landing has ended, by an `end`
    #: record beside an unanswered ready one (dispatch.md §2.2). A bump's merge ends nothing.
    MERGED_PAST_QUEUE = 'merged-past-queue'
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
    #: `directory <path>`.
    about: str
    detail: str

    def __str__(self) -> str:
        return f'{self.anomaly.value}: {self.about} {self.detail}'


def left(live: Collection[str], workspaces: Sequence[str], built: products.Products) -> tuple[list[str], list[Path]]:
    """What this machine has of no live dispatch, where `live` are the workspaces those name: `jj` workspaces, and directories."""
    strays = [name for name in workspaces if name != PRIMARY_WORKSPACE and name not in live]
    return strays, [directory for directory in built.found() if directory.name not in live]


def _past_the_queue(forge: PullForge, pull: Merge, claimed: Collection[int]) -> str | None:
    """What is left to do about `pull`, where no landing has ended the dispatch that opened it; None where one has.

    That one has left an `end` record of the dispatch, as an abandonment does
    too, and an unanswered ready record of `pull`, as only a landing leaves
    standing (a pull request left out of the queue and then abandoned has its
    ready record answered). The records read are those of the issues that its
    description names. `claimed` are the issues that carry the claim label, by
    which a dispatch is live.
    """
    live, unread = False, list[str]()
    for number in sorted(ledger.references(pull.body)):
        try:
            comments = forge.comments(number)
            history = record.read(number, comments)
            if (
                openers(history.ended, pull)
                and ready.latest(number, comments, pull.number) is not None
                and not ready.answered(number, comments, pull.number)
            ):
                return None
        except (record.RecordUnreadable, Gone) as exc:
            unread.append(str(exc))
            continue
        live = live or (number in claimed and bool(openers(history.live, pull)))
    if live:
        return (
            f'where no review names {pull.head}, have what landed read first (§3). Then `dispatch merge {pull.number} '
            f'{pull.head} --queue`, with `--remains` where its issue stays open, from the session that holds its dispatch, '
            'has the next landing close it out'
        )
    if unread:
        return f'an issue that it names does not read: {"; ".join(unread)}'
    return 'no live dispatch is left to end, and nothing says that what landed was reviewed: have it read (§3)'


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
                Finding(Anomaly.UNLABELED, f'#{issue.number}', f'lacks {lack}') for lack in ledger.missing(issue.labels)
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
    log.info('reading what merged lately, and then the queue at main')
    merged = forge.merges()
    owed = [pull for pull in map(forge.pull_request, forge.queued()) if pull.state == MERGED]
    findings += [
        Finding(
            Anomaly.CLOSE_OUT_OWED,
            f'pull request #{pull.number}',
            f'has merged and carries `{QUEUE}`: `dispatch land` finishes its close-out, from any session, unless '
            'the one that landed it still runs',
        )
        for pull in owed
    ]
    closing = frozenset(number for pull in owed for number in ledger.references(pull.body))
    claimed = sorted(forge.issues(label=ledger.CLAIMED, closed=True), key=lambda issue: issue.number)
    log.info('reading the records of the issues that %d merged pull requests name', len(merged))
    for pull in merged:
        if pull.by_renovate or pull.number in {one.number for one in owed}:
            continue
        left_to_do = _past_the_queue(forge, pull, {issue.number for issue in claimed})
        if left_to_do is not None:
            findings.append(
                Finding(
                    Anomaly.MERGED_PAST_QUEUE,
                    f'pull request #{pull.number}',
                    f'merged, and no landing has closed it out: {left_to_do}',
                )
            )
    log.info('reading the records of every claimed issue')
    named: set[str] = set()
    unknown = False
    for issue in claimed:
        number = issue.number
        try:
            thread = forge.thread(number)
            live = record.dispatches(number, thread)
        except record.RecordUnreadable as exc:
            findings.append(Finding(Anomaly.RECORD_UNREADABLE, f'#{number}', str(exc)))
            unknown = True
            continue
        if not live:
            unknown = True
        named |= {d.name.workspace for d in live if d.name.workspace is not None}
        building = any(r.front is not None and r.front.role is Role.BUILDER for d in live for r in d.records)
        if number in closing:
            pass  # its close-out ends what stands on it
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
            branches = sorted({d.name.branch for d in live if d.name.branch is not None})
            pushed = [
                f'`{b}` was pushed last at {moves[0].at:%Y-%m-%d %H:%M} UTC'
                for b in branches
                if (moves := forge.updates(b))
            ]
            findings.append(
                Finding(
                    Anomaly.CLAIM_WITHOUT_PULL,
                    f'#{number}',
                    f'is claimed for a build, with no pull request open: {", ".join(pushed) or "nothing of it is pushed"}',
                )
            )
        if number not in closing and issue.open:
            findings += [
                Finding(Anomaly.DESIGN_LEFT_LIVE, f'#{number}', left)
                for left in ledger.designs_left_live(issue, live, thread)
            ]
        findings += [
            Finding(Anomaly.OPERATOR_WORD, f'#{number}', f'past {"; ".join(r.waiver.passed)}: {r.waiver.quote!r}')
            for d in live
            for r in d.records
            if r.waiver is not None
        ]
    log.info('reading the dispatch directories under %s', built.root)
    strays, directories = left(named, workspaces, built)
    findings += [
        Finding(Anomaly.WORKSPACE_WITHOUT_RECORD, f'workspace {name}', 'is named by no live dispatch')
        for name in strays
    ]
    if unknown:
        log.warning(
            'not judging the directories under %s: a claimed issue has records that do not read, or no live dispatch',
            built.root,
        )
        return findings
    findings += [
        Finding(
            Anomaly.DIRECTORY_WITHOUT_RECORD,
            f'directory {directory}',
            f'is named by no live dispatch; `{built.by_hand(directory)}` removes it',
        )
        for directory in directories
    ]
    return findings
