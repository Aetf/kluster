"""`dispatch claim` and `abandon`: a dispatch's start and end on the ledger.

`check` reads the forge and returns every precondition the dispatch fails,
each a `Refusal` naming its `Precondition`, so a refused claim reports all of
what stands in its way at once. `claim` changes the forge only when `check`
returns none. What each precondition is, and the section of
dispatch.md it comes from, is `Precondition`'s.

Every brief, whatever its role, is then asked about whole by each model
gate whose trigger names it (`ask_about_brief`, model-gates.md §2.2), and by
none where no trigger does, each gate's canon read from the dispatcher's
checkout and its tools reading the repository at the commit that checkout
is at. Their verdicts land in the dispatcher's log, which is where the
claim is run and where the brief can still be rewritten before the agent
is spawned, and not on a pull request, which is public while a brief may
name what a public page must not. They refuse nothing, whatever status a
gate's calibration earns: that status is measured on pull requests, and
says nothing of how the gate reads a brief.

A claim handed the dispatches' directories, as the command line hands them,
also writes the project's release age at their root
(`products.Products.hold_release_age`), before it asks a gate or posts a
record, so no dispatch starts where that failed.

The forge is read by `check` and written after the gates answer, so the
window between the two runs as long as the model takes, and another session
that claims the same issue inside it passes the same check. The record that
was posted first holds the issue (`record.read`), so each session reads the
issue again once its own stands, and refuses where another holds it (`_yield`).
The label goes on after
the record, so a check that falls between the two finds a record on an issue
with no label: it refuses while that record is younger than `LABELS`, and
takes an older one for a claim that died there.

Each step posts its record before it changes a claim label. A record on an
issue with no claim label holds nothing, so a step that fails between the two
leaves nothing its own session's retry trips on: the retry finds no claim
label and starts a new run. An issue's claim is its label, and the dispatches its records hold
live under it (`record`) are each read on their own: every one of them is
the session's that holds the issue. The label goes on after every record but
a review's, whether or not `check` found it, since a merge or an abandonment
may have taken it off between the check and the record, which would then sit
under none. The issue is then read once more (`_settle`), since one may land
between the record and the label too: a label gone goes on again, and an issue
closed is reopened. It is reopened rather than the claim refused, because the
record and the label stand by then, and a refusal would leave the dispatch
they make live on a closed issue, which the readers of claimed issues do not
list. A review's claim leaves the issue as it finds it: where the label came
off, what it was to review has ended.
"""

from __future__ import annotations

import enum
import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import cache

from kluster.lib import workstation

from . import ledger, milestones, prcheck, record, signs
from .brief import Brief, Role
from .forge import BODY, Forge, Issue, Pull
from .gates.change import Change, Changed, asks_about_briefs, brief_path
from .gates.comment import Evidence, Ran
from .gates.gate import Gate, discover
from .gates.model import Model
from .gates.run import Prepared, asked, messages, prepare
from .gates.tree import Tree, checkout
from .gates.verdict import reason
from .paths import OwnedPath, section_number, section_places
from .products import Products
from .record import Event, Record, RecordUnreadable, Waiver

log = logging.getLogger(__name__)

#: How long after its record a claim's label may still be on its way: some seconds, and more where the forge is slow.
LABELS = timedelta(minutes=10)


class Precondition(enum.StrEnum):
    """A precondition of a claim, an abandonment, a merge (`merge`) or a hold on `main` (`holds`), by what fails it.

    Its value is the word that leads the refusal's line.
    """

    #: The issue is closed (dispatch.md §4: a dispatch is of an open task).
    ISSUE_CLOSED = 'issue-closed'
    #: The issue lacks an `area/*` or `kind/*` label (§4), and is not the deploy chain's alert issue.
    UNLABELED = 'unlabeled'
    #: The front matter names another issue than the one being claimed (§1.1).
    BRIEF_ISSUE = 'brief-issue'
    #: Another dispatcher holds a live dispatch of the issue, or a claim label
    #: stands with no live dispatch to say whose it is (§2 rule 1).
    CLAIMED = 'claimed'
    #: A review of an issue this dispatcher holds no live dispatch of (§3), an
    #: abandonment of a dispatch no live one is named by, or a merge of a pull
    #: request whose live dispatch another dispatcher session holds (§2 rule 4).
    NOT_HELD = 'not-held'
    #: A brief naming neither a workspace nor a branch, which would leave its
    #: dispatch without a name to amend it or end it by alone (§2.1).
    UNNAMED = 'unnamed'
    #: A brief that does not fit the comment that records it (§2.1).
    BRIEF_SIZE = 'brief-size'
    #: Records do not read (§2.1): the issue's own, or those of an issue a
    #: merge closes that carries a claim label, so nothing says no dispatch on
    #: it is live.
    RECORD_UNREADABLE = 'record-unreadable'
    #: A second issue for a session that builds one, or a build by a session
    #: that holds another issue (§1.3).
    SESSION_BUILDS = 'session-builds'
    #: The title of an RFC slice's issue, or of the pull request a merge
    #: lands, does not lead with the slice (rfc.md §3.4).
    RFC_TITLE = 'rfc-title'
    #: An owned path narrowed to a section the dispatcher's checkout does not
    #: hold, or holds more than once (§1.1).
    SECTION = 'section'
    #: The design that the issue's milestone names is not approved, or is
    #: blocked by an open issue (§3.1; `milestones`).
    DESIGN = 'design'
    #: A serialized file is already held by another claim or an open pull
    #: request (§2 rule 3).
    SERIALIZED = 'serialized'
    #: The pull request a merge lands is closed without a merge.
    CLOSED = 'closed'
    #: An issue the merge closes carries a live dispatch the merge does not
    #: end: on the dispatch's own issue, one beside the dispatches of the pull
    #: request; on any other issue the description closes, any at all.
    OTHERS_LIVE = 'others-live'
    #: The description of the pull request a merge lands does not hold its form (§1.1).
    DESCRIPTION = 'description'
    #: The head a merge is given is not a full SHA, or the forge's head is
    #: neither it nor an exact rebase of it (§2 rule 8).
    HEAD = 'head'
    #: No review was dispatched for the pull request, or none names the head a merge is given (§3).
    REVIEW = 'review'
    #: A record that leaves its issue open, and no word of what remains (§4).
    REMAINS = 'remains'
    #: A pull request of Renovate's that no dispatch names, and that holds
    #: another's commit or is given what only an issue may hold (§2.1).
    BUMP = 'bump'
    #: A ready record that names a resource step of `physical`, of a merge
    #: that closes the issue its approval is asked for on (§2.1).
    APPROVAL = 'approval'
    #: Another issue holds `main` already (§2.1).
    MAIN_HELD = 'main-held'
    #: A hold on `main` with no word of why.
    REASON = 'reason'


@dataclass(frozen=True)
class Refusal:
    precondition: Precondition
    detail: str

    def __str__(self) -> str:
        return f'{self.precondition.value}: {self.detail}'


class Refused(Exception):
    """A step fails a precondition of its own; nothing on the forge or in the repository was changed."""

    def __init__(self, refusals: Sequence[Refusal]) -> None:
        super().__init__('\n'.join(map(str, refusals)))
        self.refusals = tuple(refusals)


@dataclass(frozen=True)
class Verdict:
    """What a dispatch found: what `check` reads, and the model gates' run over the brief, which `claim` adds once `check` passes."""

    issue: Issue
    refusals: tuple[Refusal, ...]
    #: What the milestone's design still waits for, where an operator's word let the dispatch past it.
    passed: tuple[str, ...]
    #: The issue's own live dispatches.
    own: tuple[record.Dispatch, ...]
    #: How many records the issue held.
    records: int = 0
    #: Where an owned path can touch another claim's paths or an open pull
    #: request's files: recorded and printed, never refused (§2 rule 2).
    overlaps: tuple[str, ...] = ()
    #: The open issues that block the issue's own, for which its pull request
    #: waits in the queue: recorded and printed, never refused (§4).
    blockers: tuple[str, ...] = ()
    #: The model gates' run over the brief (`ask_about_brief`); None from `check`, or with no brief file.
    brief_evidence: Evidence | None = None


class WordRefused(ValueError):
    """An operator's word that is blank: it would pass a gate and leave no quote behind."""


def refuse_blank_word(word: str | None) -> None:
    """Refuse a given operator's word that holds nothing but whitespace."""
    if word is not None and not word.strip():
        raise WordRefused("the operator's word is blank; quote the words the operator gave")


@dataclass(frozen=True)
class Dispatch:
    """Who dispatches what: the brief, the dispatcher session, and the operator's word if it was given."""

    brief: Brief
    session: str
    #: The operator's words, quoted, that license a build ahead of its milestone's design.
    operator_word: str | None = None
    #: The name of the brief's file, by which the model gates are shown it; a
    #: dispatch made without it, as the ledger's own cases make one, is asked
    #: about by no gate.
    file: str | None = None

    def __post_init__(self) -> None:
        refuse_blank_word(self.operator_word)


def _held(issue: Issue, own: Sequence[record.Dispatch], dispatch: Dispatch) -> Refusal | None:
    """The refusal when another dispatcher holds a live dispatch of `issue`, or a claim label stands with none."""
    if not ledger.claimed(issue):
        return None
    if not own:
        return Refusal(
            Precondition.CLAIMED,
            f'#{issue.number} carries a claim label and no live dispatch record; `dispatch abandon` ends that claim, '
            "on the operator's word where no dispatch was ever recorded there",
        )
    others = [d for d in own if d.live.session != dispatch.session]
    if others:
        held = '; '.join(f'{d.name} by dispatcher session {d.live.session}' for d in others)
        return Refusal(
            Precondition.CLAIMED,
            f'#{issue.number} carries live dispatches of another session: {held}; dispatch.md §2.1, "Taking over", says when another may go on with it',
        )
    return None


def _others(live: Collection[record.Dispatch], session: str) -> str:
    """Those of `live` that are other sessions', in words; empty for none."""
    return '; '.join(f'{d.name} by dispatcher session {d.live.session}' for d in live if d.live.session != session)


def _one_issue(dispatch: Dispatch, number: int, claims: Collection[record.Dispatch]) -> list[Refusal]:
    """The refusal where the session would hold two issues, `number` among them, and build one of them itself.

    `claims` are the live dispatches of every claimed issue whose records
    read. Whether the session holds an issue whose records do not is
    unknown, and refuses nothing.
    """
    others = [c for c in claims if c.issue != number and c.live.session == dispatch.session]
    building = next((c for c in others if c.front.session_builds), None)
    if building is not None:
        return [
            Refusal(
                Precondition.SESSION_BUILDS,
                f'this session builds #{building.issue} ({building.name}), and a session that builds holds no second '
                f'issue: claim #{number} once `dispatch merge` or `dispatch abandon {building.issue}` has ended that '
                f'dispatch or from another session, or claim #{building.issue} again without `session_builds`, which '
                'gives the build to an agent',
            )
        ]
    if dispatch.brief.front.session_builds and others:
        held = ', '.join(f'#{n}' for n in sorted({c.issue for c in others}))
        return [
            Refusal(
                Precondition.SESSION_BUILDS,
                f'the brief says that this session builds #{number}, and the session holds {held}: take '
                '`session_builds` out of the brief and give the build to an agent, or claim it once `dispatch merge` '
                'or `dispatch abandon` has ended every other dispatch of the session',
            )
        ]
    return []


def _design(forge: Forge, issue: Issue) -> list[str]:
    """What the designs of `issue`'s milestone still wait for; empty where it is on none, or on one that names none."""
    if issue.milestone is None:
        return []
    log.info('reading what the design of %s waits for', issue.milestone)
    designs = [d for m in forge.milestones() if m.title == issue.milestone for d in milestones.designs(m)]
    if not designs:
        log.info('%s names no design issue, so its work waits for none', issue.milestone)
    return [why for design in designs for why in milestones.waits(forge, design)]


def _overlap_detail(other: record.Dispatch, session: str, open_pulls: Sequence[Pull]) -> str:
    """Holder session and open pull requests of an overlapping dispatch, parenthesized; empty where none apply."""
    details = [
        *([f'session {other.live.session}'] if other.live.session != session else ()),
        *(f'open in #{p.number}, queued' if p.queued else f'open in #{p.number}' for p in open_pulls),
    ]
    return f' ({"; ".join(details)})' if details else ''


def _opens(dispatch: record.Dispatch, pull: Pull) -> bool:
    """Whether `dispatch` opened `pull`, by its branch or by a design's `pr` (`prcheck.openers`)."""
    front = prcheck.opening(dispatch)
    if front is None:
        return False
    return (bool(pull.branch) and dispatch.name.branch == pull.branch) or (
        front.role is Role.DESIGN and front.pr == pull.number
    )


def _overlaps(
    owned: Sequence[OwnedPath],
    issue: int,
    session: str,
    claims: Collection[record.Dispatch],
    unknown: Collection[int],
    pulls: Collection[Pull],
    serialized: frozenset[str],
    text_of: Callable[[str], str | None],
) -> tuple[list[Refusal], list[str]]:
    """The serialized files' refusals, and the deduplicated overlaps with other claims and pull requests, which only note.

    `claims` are the live dispatches of every claimed issue, and `unknown`
    the claimed issues whose paths cannot be read: a record that does not
    read, or a claim label with no live dispatch. A claim of a serialized file
    refuses while any stands, since any of them may hold it. A bot's pull
    request holds no paths: it is a pin or a lock file moving, whose conflict
    the next rebase answers.

    Each live-dispatch overlap names the other holder's session where it
    differs from `session`, and each open non-bot pull request that dispatch
    opened (by its branch, or by a design's `pr`), noting when queued. A file
    another pull request changes is noted (marking when queued) where no live
    dispatch that opened it owns some of the file. Where one does, the file is
    read by what those dispatches own of it, which the comparison with the
    claims has judged. A pull request that changes the file outside them is
    the finding of `prcheck.owned`, and is not noted here. `text_of` reads the
    documents whose sections are compared.
    """
    own = [c for c in claims if c.issue == issue]
    others = [c for c in claims if c.issue != issue]
    strangers = [
        p
        for p in pulls
        if not p.by_bot and issue not in ledger.references(p.body) and not any(_opens(d, p) for d in own)
    ]
    ordered = sorted(strangers, key=lambda pull: pull.number)
    unread = sorted(n for n in unknown if n != issue)
    notes: list[str] = [f"#{n}'s paths are unknown" for n in unread] if owned else []
    for path in owned:
        for other in others:
            detail = _overlap_detail(other, session, [p for p in ordered if _opens(other, p)])
            for theirs in other.owned:
                if path.overlaps(theirs, text_of):
                    notes.append(f'{path} can touch what #{other.issue} owns as {theirs}{detail}')
        for pull in strangers:
            bounds = [theirs for other in others if _opens(other, pull) for theirs in other.owned]
            touched = sorted(f for f in pull.files if path.owns(f) and not any(theirs.owns(f) for theirs in bounds))
            if touched:
                suffix = ' (queued)' if pull.queued else ''
                notes.append(f'{path} owns {", ".join(touched)}, open in #{pull.number}{suffix}')
    refusals: list[Refusal] = []
    held = sorted(name for name in serialized if any(path.owns(name) for path in owned))
    refusals += [
        Refusal(Precondition.SERIALIZED, f"{name} is serialized and #{n}'s paths cannot be read")
        for name in held
        for n in unread
    ]
    for name in held:
        refusals += [
            Refusal(Precondition.SERIALIZED, f'{name} is serialized and #{other.issue} owns it')
            for other in others
            if any(theirs.owns(name) for theirs in other.owned)
        ]
        refusals += [
            Refusal(Precondition.SERIALIZED, f'{name} is serialized and open pull request #{pull.number} touches it')
            for pull in strangers
            if name in pull.files
        ]
    return refusals, list(dict.fromkeys(notes))


def _checkout(path: str) -> str | None:
    file = workstation.repo_root() / path
    return file.read_text() if file.is_file() else None


def _unplaced(file: str, section: str, text: str | None) -> str | None:
    """Why `section` is not one section of `file`, whose text is `text`, and what to own instead; None where it is one."""
    adding = 'a brief that adds a section owns the section it goes into, or the file whole'
    if text is None:
        return f"the dispatcher's checkout holds no such file; {adding}"
    places = section_places(text, section)
    if len(places) == 1:
        return None
    number = section_number(section)
    if number is not None and number != section:
        places = section_places(text, number)
        if len(places) == 1:
            return (
                f"`{file}#{number}` is that section: a section is named by its number alone, or by its heading's "
                'whole text, one section to a path'
            )
    if places:
        return f"{len(places)} sections of it go by that name in the dispatcher's checkout; own the section that holds them"
    return f"no section of it goes by that name in the dispatcher's checkout; {adding}"


def _sections(owned: Sequence[OwnedPath], text_of: Callable[[str], str | None]) -> list[Refusal]:
    """The refusal of each owned section that is not one section of its file as `text_of` reads it."""
    whys = [
        (path, _unplaced(path.path, path.section, text_of(path.path))) for path in owned if path.section is not None
    ]
    return [Refusal(Precondition.SECTION, f'{path}: {why}') for path, why in whys if why is not None]


def check(
    forge: Forge,
    dispatch: Dispatch,
    number: int,
    serialized: frozenset[str],
    text_of: Callable[[str], str | None] = _checkout,
    now: datetime | None = None,
) -> Verdict:
    """Every precondition the dispatch of issue `number` under `dispatch` fails.

    `text_of` reads a path of the tree whose sections the owned paths name:
    the dispatcher's checkout. `now` is the time, the machine's where none is
    given.
    """
    front = dispatch.brief.front
    log.info('reading #%d and its records', number)
    issue = forge.issue(number)
    refusals: list[Refusal] = []
    comments = forge.thread(number)
    try:
        history = record.read(number, comments)
        own = history.live if ledger.claimed(issue) else ()
        young = [record.parse(number, c) for c in comments if (now or datetime.now(UTC)) - c.at < LABELS]
    except RecordUnreadable as exc:
        return Verdict(issue, (Refusal(Precondition.RECORD_UNREADABLE, str(exc)),), (), ())
    if front.issue != number:
        refusals.append(Refusal(Precondition.BRIEF_ISSUE, f'the brief names #{front.issue}, not #{number}'))
    if front.workspace is None and front.branch is None:
        refusals.append(
            Refusal(
                Precondition.UNNAMED, 'the brief names neither a `workspace` nor a `branch`, which name its dispatch'
            )
        )
    if not issue.open:
        refusals.append(Refusal(Precondition.ISSUE_CLOSED, f'#{number} is closed'))
    refusals += [
        Refusal(Precondition.UNLABELED, f'#{number} lacks {lack}')
        for lack in (ledger.missing(issue.labels) if not issue.deploy_alert else ())
    ]
    held = _held(issue, own, dispatch)
    if held is not None:
        refusals.append(held)
    begun = _others([d for d in history.live if d.live in young], dispatch.session)
    if begun and not ledger.claimed(issue):
        why = f'#{number} is being claimed: {begun}. Where that stopped, a claim passes {LABELS.seconds // 60} minutes after it'
        refusals.append(Refusal(Precondition.CLAIMED, why))
    if front.role is Role.REVIEW:
        if not own:
            refusals.append(
                Refusal(Precondition.NOT_HELD, f'#{number} carries no live dispatch of this session to review under')
            )
        return Verdict(issue=issue, refusals=tuple(refusals), passed=(), own=own, records=history.records)
    if front.rfc is not None and not issue.title.startswith(f'{front.rfc}:'):
        refusals.append(Refusal(Precondition.RFC_TITLE, f'the title of #{number} does not lead with `{front.rfc}:`'))
    refusals += _sections(front.owned, text_of)
    waits = _design(forge, issue) if front.role is Role.BUILDER else []
    passed = tuple(waits) if dispatch.operator_word is not None else ()
    if not passed:
        refusals += [Refusal(Precondition.DESIGN, f'{issue.milestone}: {why}') for why in waits]
    blockers = tuple(str(blocker) for blocker in forge.blockers(number) if blocker.open)
    log.info('reading every live dispatch and open pull request')
    read = ledger.claims(forge)
    claims = [live for found in read.live.values() for live in found]
    refusals += _one_issue(dispatch, number, claims)
    unknown = [n for n, found in read.live.items() if not found] + list(read.unreadable)
    serial, overlaps = _overlaps(
        front.owned, number, dispatch.session, claims, unknown, forge.pulls(), serialized, text_of
    )
    refusals += serial
    return Verdict(
        issue=issue,
        refusals=tuple(refusals),
        passed=passed,
        own=own,
        records=history.records,
        overlaps=tuple(overlaps),
        blockers=blockers,
    )


def _record(dispatch: Dispatch, event: Event, verdict: Verdict) -> str:
    word, passed = dispatch.operator_word, verdict.passed
    return Record(
        event=event,
        session=dispatch.session,
        front=dispatch.brief.front,
        brief=dispatch.brief.sha256,
        waiver=Waiver(quote=word, passed=passed) if word is not None and passed else None,
        start=not ledger.claimed(verdict.issue),
        after=verdict.records,
        overlaps=verdict.overlaps,
        blockers=verdict.blockers,
        shown=(record.quoted(dispatch.brief.text),),
    ).render()


def _too_long(body: str) -> list[Refusal]:
    """The refusal of a record the forge would not take, with what a cloud session's proxy adds to it counted."""
    over = len(body) + len(record.ATTRIBUTION) + 2 - BODY
    if over <= 0:
        return []
    why = f'the record of this claim holds the whole brief, and is {over} characters longer than a comment may be'
    return [Refusal(Precondition.BRIEF_SIZE, f'{why}, which is {BODY}: shorten the brief by as much')]


def _checkout_tree() -> Tree:
    return checkout(workstation.repo_root())


@dataclass(frozen=True)
class Asking:
    """What a brief is asked through: the gates, the tree their canonical sections are read from, the model, and the tree their tools read."""

    gates: Sequence[Gate]
    #: The text of a path in the tree the canon is read from; None where it holds no such file.
    canon: Callable[[str], str | None]
    #: Made only where a gate is shown the brief.
    model: Callable[[], Model]
    #: The repository the gates' tools read; made only where a gate is shown the brief.
    tree: Callable[[], Tree] = _checkout_tree


@cache
def workstation_asking() -> Asking:
    """This checkout's gates, their canon as the checkout holds it, and the model the register's key asks."""
    return Asking(tuple(discover()), _checkout, messages)


def ask_about_brief(name: str, brief: Brief, issue: Issue, asking: Asking) -> Evidence:
    """Every gate whose trigger names the brief, asked about it whole: the run, as evidence at the brief's hash.

    The brief, whose file is called `name`, is read as a change that writes
    the whole of one file, at the path `gates.change.brief_path` gives it from
    the areas of the issue. A
    gate asks about it where a pattern of its trigger names briefs and
    matches that path (`gates.change.asks_about_briefs`), and is shown it
    whole. Each gate's canonical section is read from the tree
    `asking.canon` reads, its tools read the tree `asking.tree` makes, and
    the gate is made ready and asked as a pull request's gates are
    (`gates.run.prepare`, `gates.run.asked`).
    """
    areas = [label.removeprefix(ledger.AREA) for label in issue.labels if label.startswith(ledger.AREA)]
    path = brief_path(areas, name)
    written = Changed(path, 'A', ((1, brief.text.count('\n') + 1),))
    change = Change(head=brief.sha256, files=(written,), text=lambda asked: brief.text if asked == path else None)
    prepared: list[Prepared] = []
    unread: list[Ran] = []
    asks = [g for g in asking.gates if asks_about_briefs(g.spec.trigger, path)]
    if asks:
        tree = asking.tree()
        for gate in asks:
            ready = prepare(gate, asking.canon, change, tree)
            if isinstance(ready, Prepared):
                prepared.append(ready)
            else:
                unread.append(ready)
    log.info('asking %s about the brief', ', '.join(p.gate.name for p in prepared) or 'no gate')
    return Evidence(brief.sha256, tuple(asked(prepared, asking.model) + unread))


def _logged(evidence: Evidence) -> None:
    """Log every gate's run over the brief, each finding and each place left undecided, whatever its status."""
    for ran in evidence.gates:
        log.info('%s on the brief, %s: %s; %d places recorded', ran.gate, ran.status, ran.said, len(ran.entries))
        for entry in ran.open:
            why = reason(entry.samples) if entry.finding else 'no verdict: too few of its samples answered'
            log.warning('%s, %s: %s: %s', ran.gate, ran.status, entry.place, why)


def _ask(dispatch: Dispatch, verdict: Verdict, asking: Asking | None) -> Verdict:
    """`verdict` with the brief gates' run, which is logged and refuses nothing."""
    if dispatch.file is None:
        return verdict
    evidence = ask_about_brief(dispatch.file, dispatch.brief, verdict.issue, asking or workstation_asking())
    _logged(evidence)
    return replace(verdict, brief_evidence=evidence)


def _settle(forge: Forge, number: int, name: record.Name) -> None:
    """Read issue `number` once more, and leave the dispatch `name`, claimed just now, live on an open issue."""
    issue = forge.issue(number)
    if not ledger.claimed(issue):
        log.warning('`%s` came off #%d as it was claimed; labeling it again', ledger.CLAIMED, number)
        forge.relabel(number, add=[ledger.CLAIMED])
    if not issue.open:
        log.warning('#%d closed since it was checked; reopening it, where %s is live', number, name)
        forge.reopen(number, f'Reopened by the claim of {name}, which is live on it.')


def _yield(forge: Forge, number: int, session: str) -> None:
    """Refuse where another session holds issue `number`, whose record came before the one that `session` posted now."""
    others = _others(record.dispatches(number, forge.comments(number)), session)
    if others:
        raise Refused([Refusal(Precondition.CLAIMED, f'#{number} was claimed since it was checked: {others}')])


def claim(
    forge: Forge,
    dispatch: Dispatch,
    number: int,
    serialized: frozenset[str],
    asking: Asking | None = None,
    built: Products | None = None,
    text_of: Callable[[str], str | None] = _checkout,
    now: datetime | None = None,
) -> Verdict:
    """Claim issue `number` for the dispatch: the record, then `in-flight`. Raises `Refused`.

    Once every precondition passes, this checkout's release age is written at
    the root of `built`, where it is given, and the brief is asked about by
    the gates of `asking`, this checkout's where none is given
    (`ask_about_brief`). Where another session claimed the issue since the
    check, this claim gives way to it (`_yield`), and where the issue closed
    since then, it is reopened (`_settle`). A review's claim posts the record
    alone. `text_of` and `now` are `check`'s.
    """
    verdict = check(forge, dispatch, number, serialized, text_of, now)
    body = _record(dispatch, Event.CLAIM, verdict)
    if refusals := [*verdict.refusals, *_too_long(body)]:
        raise Refused(refusals)
    if built is not None:
        built.hold_release_age(workstation.repo_root())
    verdict = _ask(dispatch, verdict, asking)
    log.info('posting the dispatch record on #%d', number)
    forge.comment(number, body)
    log.info('reading #%d again, for a claim that another session posted since it was checked', number)
    _yield(forge, number, dispatch.session)
    if dispatch.brief.front.role is not Role.REVIEW:
        log.info('labeling #%d `%s`', number, ledger.CLAIMED)
        forge.relabel(number, add=[ledger.CLAIMED])
        _settle(forge, number, record.Name.of(dispatch.brief.front))
    return verdict


@dataclass(frozen=True)
class Abandoned:
    """What `abandon` ended, and what it left live."""

    #: The names the `end` record gives.
    ended: tuple[record.Name, ...]
    #: The dispatches of the issue still live, under the claim label where it stands.
    standing: tuple[record.Dispatch, ...]


def quiet(forge: signs.SignsForge, issue: Issue, held: Sequence[record.Dispatch], now: datetime) -> signs.Sign:
    """The last sign of the session whose live dispatches on `issue` are `held`, once any session may end them.

    Raises `Refused` where the claim waits, for the operator or in the queue,
    or where the session gave a sign since.
    """
    session, number = held[0].live.session, issue.number
    whose = f'#{number} is claimed by dispatcher session {session} (dispatch.md §2.1, "Taking over"), and'
    pulls = [pull for pull, body in forge.described() if number in ledger.references(body)]
    waits = signs.waits(forge, issue, pulls)
    if waits is not None:
        raise Refused(
            [
                Refusal(
                    Precondition.CLAIMED,
                    f"{whose} {waits}: a claim that waits is not quiet, and ending it takes the operator's word",
                )
            ]
        )
    hours = signs.QUIET.total_seconds() / 3600
    last = signs.last(forge, issue, session, [d.name.branch for d in held if d.name.branch is not None], pulls, now)
    if now - last.at < signs.QUIET:
        raise Refused(
            [
                Refusal(
                    Precondition.CLAIMED,
                    f'{whose} its last sign was {last}. Any session may end it once that is {hours:.0f} hours ago, or on '
                    "the operator's word",
                )
            ]
        )
    return last


def _was_quiet(session: str, last: signs.Sign) -> str:
    """What the `end` record says of a claim that was ended as quiet."""
    return (
        f'**Quiet**: dispatcher session `{session}` has given no sign for {signs.QUIET.total_seconds() / 3600:.0f} '
        f'hours, and its last on this issue was {last}.'
    )


def abandon(
    forge: signs.SignsForge,
    number: int,
    session: str,
    operator_word: str | None,
    dispatch: str | None = None,
    *,
    note: str | None = None,
    now: datetime | None = None,
) -> Abandoned:
    """End dispatches of issue `number` with an `end` record naming them. Raises `Refused`.

    With `dispatch`, a workspace or a branch, it ends the live dispatches
    whose name holds it, and refuses where none does; without, every
    dispatch live on the issue. The claim label comes off once no dispatch
    on the issue stays live, and no workspace is touched. `note` says where
    the work stands, for the session that goes on with it.

    Ending a dispatch of another session takes that session's being quiet
    (`quiet`), whose last sign the `end` record names, or the operator's
    word, which it quotes. A claim with no record, or none that reads, takes
    the word. A label that an `end` left on, as one does that stopped before
    its second write, any session takes off. `now` is the time, the machine's where none is given.
    """
    refuse_blank_word(operator_word)
    issue = forge.issue(number)
    if not ledger.claimed(issue):
        raise Refused([Refusal(Precondition.NOT_HELD, f'#{number} carries no claim label')])
    try:
        history = record.read(number, forge.comments(number))
    except RecordUnreadable as exc:
        if dispatch is not None:
            raise Refused([Refusal(Precondition.RECORD_UNREADABLE, str(exc))]) from exc
        history = None
    own = history.live if history is not None else ()
    left = history is not None and not own and bool(history.ended)
    ending = own if dispatch is None else tuple(d for d in own if dispatch in (d.name.workspace, d.name.branch))
    if dispatch is not None and not ending and not left:
        raise Refused([Refusal(Precondition.NOT_HELD, f'no live dispatch on #{number} is named {dispatch}')])
    holders = sorted({d.live.session for d in ending})
    holder = ' and '.join(f'dispatcher session {s}' for s in holders) if ending else 'no record'
    if history is None:
        holder = 'a record that does not read'
    mine = left or holders == [session]
    shown = [f'**Where the work stands**: {note}'] if note is not None else []
    waiver: Waiver | None = None
    what = 'the claim' if dispatch is None else '; '.join(str(d.name) for d in ending)
    if not mine:
        if operator_word is not None:
            waiver = Waiver(quote=operator_word, passed=(f'{what} of {holder}',))
        elif ending:
            now = now or datetime.now(UTC)
            shown += [
                _was_quiet(other, quiet(forge, issue, [d for d in own if d.live.session == other], now))
                for other in holders
                if other != session
            ]
        else:
            why = f"{what} on #{number} is {holder}'s; ending it takes the operator's word"
            raise Refused([Refusal(Precondition.CLAIMED, why)])
    log.info('posting the end record on #%d', number)
    ends = tuple(d.name for d in ending)
    forge.comment(number, Record(Event.END, session, waiver=waiver, ends=ends, shown=tuple(shown)).render())
    standing = tuple(d for d in own if d.name not in ends)
    if not standing:
        forge.relabel(number, remove=[ledger.CLAIMED])
    return Abandoned(ended=ends, standing=standing)
