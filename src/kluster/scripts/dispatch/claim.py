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
window between the two runs as long as the model takes. Another dispatcher
that claims the same issue inside it passes the same check, and both post a
record.

Each step posts its record before it changes a claim label. A record on an
issue with no claim label is never read, so a step that fails between the two
leaves nothing a retry trips on: the retry finds no claim label and starts a
new run. An issue's claim is its label, and the dispatches its records hold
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
from functools import cache

from kluster.lib import workstation

from . import ledger, milestones, record
from .brief import Brief, Role
from .forge import Forge, Issue, Pull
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


class Precondition(enum.StrEnum):
    """A precondition of a claim, an abandonment, a merge (`merge`) or a hold on `main` (`holds`), by what fails it.

    Its value is the word that leads the refusal's line.
    """

    #: The issue is closed (dispatch.md §4: a dispatch is of an open task).
    ISSUE_CLOSED = 'issue-closed'
    #: The issue lacks an `area/*` or `kind/*` label or a milestone (§4), and is not the deploy chain's alert issue.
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
    #: An earlier phase is not formally closed, or a milestone's title can be
    #: placed neither among the phases nor beside them (§3.1, §4; `milestones`).
    MILESTONE = 'milestone'
    #: The phase's design issue is not approved, or not named (§3.1).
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
    #: neither it nor the dispatcher's own rebase of it (§2 rule 8).
    HEAD = 'head'
    #: No review dispatched for the pull request names the reported head (§3).
    REVIEW = 'review'
    #: A record that leaves its issue open, and no word of what remains (§4).
    REMAINS = 'remains'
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
    """What a dispatch found: the refusals and the phases an operator's word let it past, which `check` reads, and the model gates' run over the brief, which `claim` adds once `check` passes."""

    issue: Issue
    refusals: tuple[Refusal, ...]
    passed: tuple[milestones.NotClosed, ...]
    #: The issue's own live dispatches.
    own: tuple[record.Dispatch, ...]
    #: Where an owned path can touch another claim's paths or an open pull
    #: request's files: recorded and printed, never refused (§2 rule 2).
    overlaps: tuple[str, ...] = ()
    #: The model gates' run over the brief (`ask_about_brief`); None from `check`, or with no brief file.
    brief_evidence: Evidence | None = None


class WordRefused(ValueError):
    """An operator's word that is blank: it would pass a gate and leave no quote behind."""


def refuse_blank_word(word: str | None) -> None:
    """Refuse a given operator's word that holds nothing but whitespace."""
    if word is not None and not word.strip():
        raise WordRefused("the operator's word is blank; quote the words the operator gave")


@dataclass(frozen=True)
class BriefFile:
    """A brief as its file holds it: the file's name, and its text, which the model gates read."""

    name: str
    text: str


@dataclass(frozen=True)
class Dispatch:
    """Who dispatches what: the brief, the dispatcher session, and the operator's word if it was given."""

    brief: Brief
    session: str
    #: The operator's words, quoted, that license going past a phase not formally closed.
    operator_word: str | None = None
    #: The brief's file, which the model gates read; a dispatch made without
    #: it, as the ledger's own cases make one, is asked about by no gate.
    file: BriefFile | None = None

    def __post_init__(self) -> None:
        refuse_blank_word(self.operator_word)


def _held(issue: Issue, own: Sequence[record.Dispatch], dispatch: Dispatch) -> Refusal | None:
    """The refusal when another dispatcher holds a live dispatch of `issue`, or a claim label stands with none."""
    if not ledger.claimed(issue):
        return None
    if not own:
        return Refusal(
            Precondition.CLAIMED,
            f'#{issue.number} carries a claim label and no live dispatch record; `dispatch abandon` ends that claim '
            "on the operator's word",
        )
    others = [d for d in own if d.live.session != dispatch.session]
    if others:
        held = '; '.join(f'{d.name} by dispatcher session {d.live.session}' for d in others)
        return Refusal(Precondition.CLAIMED, f'#{issue.number} carries live dispatches of another session: {held}')
    return None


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


def _gates(
    forge: Forge, issue: Issue, role: Role, operator_word: str | None
) -> tuple[list[Refusal], list[milestones.NotClosed]]:
    """The milestone gate and the design gate, for a dispatch of `issue` in `role`."""
    if issue.milestone is None or milestones.beside(issue.milestone):
        return [], []
    log.info('reading the state of the phases before %s', issue.milestone)
    every = forge.milestones()
    number = milestones.phase(issue.milestone)
    unplaced = milestones.unreadable(every)
    if number is None or unplaced:
        return [
            Refusal(Precondition.MILESTONE, f'{title!r} is neither a phase `M<n> …` nor `Parallel`')
            for title in unplaced
        ], []
    open_ = [found for m in milestones.earlier(every, number) if (found := milestones.formally_closed(forge, m))]
    refusals: list[Refusal] = []
    passed: list[milestones.NotClosed] = []
    if open_ and operator_word is None:
        refusals += [Refusal(Precondition.MILESTONE, f'an earlier phase is not formally closed: {n}') for n in open_]
    else:
        passed = open_
    if role is Role.BUILDER:
        refusals += _design(forge, issue.milestone, every)
    return refusals, passed


def _design(forge: Forge, title: str, every: Sequence[milestones.Milestone]) -> list[Refusal]:
    number = next((milestones.design_issue(m) for m in every if m.title == title), None)
    if number is None:
        return [
            Refusal(Precondition.DESIGN, f'{title} names no single design issue on a line `Design: Aetf/kluster-ops#N`')
        ]
    design = forge.issue(number)
    if design.open and milestones.APPROVED not in design.labels:
        return [
            Refusal(Precondition.DESIGN, f"{title}'s design issue #{number} is open and not `{milestones.APPROVED}`")
        ]
    return []


def _overlaps(
    owned: Sequence[OwnedPath],
    issue: int,
    claims: Collection[record.Dispatch],
    unknown: Collection[int],
    pulls: Collection[Pull],
    serialized: frozenset[str],
    text_of: Callable[[str], str | None],
) -> tuple[list[Refusal], list[str]]:
    """The serialized files' refusals, and the overlaps with other claims and pull requests, which only note.

    `claims` are the live dispatches of every claimed issue, and `unknown`
    the claimed issues whose paths cannot be read: a record that does not
    read, or a claim label with no live dispatch. A claim of a serialized file
    refuses while any stands, since any of them may hold it. A bot's pull
    request holds no paths: it is a pin or a lock file moving, whose conflict
    the next rebase answers.

    A file another pull request changes is noted where no live dispatch of an
    issue its description names owns some of it. Where one does, the file is
    read by what those dispatches own of it, which the comparison with the
    claims has judged. A pull request that changes the file outside them is
    the finding of `prcheck.owned`, and is not noted here. `text_of` reads the
    documents whose sections are compared.
    """
    others = [c for c in claims if c.issue != issue]
    strangers = [p for p in pulls if not p.by_bot and issue not in ledger.references(p.body)]
    unread = sorted(n for n in unknown if n != issue)
    notes: list[str] = [f"#{n}'s paths are unknown" for n in unread] if owned else []
    for path in owned:
        notes += [
            f'{path} can touch what #{other.issue} owns as {theirs}'
            for other in others
            for theirs in other.owned
            if path.overlaps(theirs, text_of)
        ]
        for pull in strangers:
            named = ledger.references(pull.body)
            bounds = [theirs for other in others if other.issue in named for theirs in other.owned]
            touched = sorted(f for f in pull.files if path.owns(f) and not any(theirs.owns(f) for theirs in bounds))
            if touched:
                notes.append(f'{path} owns {", ".join(touched)}, open in #{pull.number}')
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
    return refusals, notes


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
                'whole text'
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
) -> Verdict:
    """Every precondition the dispatch of issue `number` under `dispatch` fails.

    `text_of` reads a path of the tree whose sections the owned paths name:
    the dispatcher's checkout.
    """
    front = dispatch.brief.front
    log.info('reading #%d and its records', number)
    issue = forge.issue(number)
    refusals: list[Refusal] = []
    try:
        own = record.dispatches(number, forge.comments(number)) if ledger.claimed(issue) else ()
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
        for lack in (ledger.missing(issue.labels, issue.milestone) if not issue.deploy_alert else ())
    ]
    held = _held(issue, own, dispatch)
    if held is not None:
        refusals.append(held)
    if front.role is Role.REVIEW:
        if not own:
            refusals.append(
                Refusal(Precondition.NOT_HELD, f'#{number} carries no live dispatch of this session to review under')
            )
        return Verdict(issue=issue, refusals=tuple(refusals), passed=(), own=own)
    if front.rfc is not None and not issue.title.startswith(f'{front.rfc}:'):
        refusals.append(Refusal(Precondition.RFC_TITLE, f'the title of #{number} does not lead with `{front.rfc}:`'))
    refusals += _sections(front.owned, text_of)
    gated, passed = _gates(forge, issue, front.role, dispatch.operator_word)
    refusals += gated
    log.info('reading every live dispatch and open pull request')
    read = ledger.claims(forge)
    claims = [live for found in read.live.values() for live in found]
    refusals += _one_issue(dispatch, number, claims)
    unknown = [n for n, found in read.live.items() if not found] + list(read.unreadable)
    serial, overlaps = _overlaps(front.owned, number, claims, unknown, forge.pulls(), serialized, text_of)
    refusals += serial
    return Verdict(issue=issue, refusals=tuple(refusals), passed=tuple(passed), own=own, overlaps=tuple(overlaps))


def _record(dispatch: Dispatch, event: Event, verdict: Verdict) -> str:
    passed = tuple(map(str, verdict.passed))
    waiver = (
        Waiver(quote=dispatch.operator_word, passed=passed) if dispatch.operator_word is not None and passed else None
    )
    return Record(
        event=event,
        session=dispatch.session,
        front=dispatch.brief.front,
        brief=dispatch.brief.sha256,
        waiver=waiver,
        start=not ledger.claimed(verdict.issue),
        overlaps=verdict.overlaps,
    ).render()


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


def ask_about_brief(file: BriefFile, issue: Issue, sha256: str, asking: Asking) -> Evidence:
    """Every gate whose trigger names the brief, asked about it whole: the run, as evidence at the brief's hash.

    The brief is read as a change that writes the whole of one file, at the
    path `gates.change.brief_path` gives it from the areas of the issue. A
    gate asks about it where a pattern of its trigger names briefs and
    matches that path (`gates.change.asks_about_briefs`), and is shown it
    whole. Each gate's canonical section is read from the tree
    `asking.canon` reads, its tools read the tree `asking.tree` makes, and
    the gate is made ready and asked as a pull request's gates are
    (`gates.run.prepare`, `gates.run.asked`).
    """
    areas = [label.removeprefix(ledger.AREA) for label in issue.labels if label.startswith(ledger.AREA)]
    path = brief_path(areas, file.name)
    written = Changed(path, 'A', ((1, file.text.count('\n') + 1),))
    change = Change(head=sha256, files=(written,), text=lambda asked: file.text if asked == path else None)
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
    return Evidence(sha256, tuple(asked(prepared, asking.model) + unread))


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
    evidence = ask_about_brief(dispatch.file, verdict.issue, dispatch.brief.sha256, asking or workstation_asking())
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


def claim(
    forge: Forge,
    dispatch: Dispatch,
    number: int,
    serialized: frozenset[str],
    asking: Asking | None = None,
    built: Products | None = None,
    text_of: Callable[[str], str | None] = _checkout,
) -> Verdict:
    """Claim issue `number` for the dispatch: the record, then `in-flight`. Raises `Refused`.

    Once every precondition passes, this checkout's release age is written at
    the root of `built`, where it is given, and the brief is asked about by
    the gates of `asking`, this checkout's where none is given
    (`ask_about_brief`). Where the issue closed since the check, it is
    reopened (`_settle`). A review's claim posts the record alone. `text_of`
    is `check`'s.
    """
    verdict = check(forge, dispatch, number, serialized, text_of)
    if verdict.refusals:
        raise Refused(verdict.refusals)
    if built is not None:
        built.hold_release_age(workstation.repo_root())
    verdict = _ask(dispatch, verdict, asking)
    log.info('posting the dispatch record on #%d', number)
    forge.comment(number, _record(dispatch, Event.CLAIM, verdict))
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


def abandon(
    forge: Forge, number: int, session: str, operator_word: str | None, dispatch: str | None = None
) -> Abandoned:
    """End dispatches of issue `number` with an `end` record naming them. Raises `Refused`.

    With `dispatch`, a workspace or a branch, it ends the live dispatches
    whose name holds it, and refuses where none does; without, every
    dispatch live on the issue. The claim label comes off once no dispatch
    on the issue stays live, and no workspace is touched. Ending a dispatch
    of another session, or a claim with no record or none that reads, takes
    the operator's word, which the `end` record quotes.
    """
    refuse_blank_word(operator_word)
    issue = forge.issue(number)
    if not ledger.claimed(issue):
        raise Refused([Refusal(Precondition.NOT_HELD, f'#{number} carries no claim label')])
    try:
        own = record.dispatches(number, forge.comments(number))
        readable = True
    except RecordUnreadable as exc:
        if dispatch is not None:
            raise Refused([Refusal(Precondition.RECORD_UNREADABLE, str(exc))]) from exc
        own, readable = (), False
    ending = own if dispatch is None else tuple(d for d in own if dispatch in (d.name.workspace, d.name.branch))
    if dispatch is not None and not ending:
        raise Refused([Refusal(Precondition.NOT_HELD, f'no live dispatch on #{number} is named {dispatch}')])
    holders = sorted({d.live.session for d in ending})
    holder = ' and '.join(f'dispatcher session {s}' for s in holders) if ending else 'no record'
    if not readable:
        holder = 'a record that does not read'
    mine = readable and holders == [session]
    waiver: Waiver | None = None
    what = 'the claim' if dispatch is None else '; '.join(str(d.name) for d in ending)
    if not mine:
        if operator_word is None:
            raise Refused(
                [
                    Refusal(
                        Precondition.CLAIMED, f"{what} on #{number} is {holder}'s; ending it takes the operator's word"
                    )
                ]
            )
        waiver = Waiver(quote=operator_word, passed=(f'{what} of {holder}',))
    log.info('posting the end record on #%d', number)
    ends = tuple(d.name for d in ending)
    forge.comment(number, Record(event=Event.END, session=session, waiver=waiver, ends=ends).render())
    standing = tuple(d for d in own if d.name not in ends)
    if not standing:
        forge.relabel(number, remove=[ledger.CLAIMED])
    return Abandoned(ended=ends, standing=standing)
