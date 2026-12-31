"""`dispatch file`, `claim`, `abandon` and `audit`, against a forge of the cases' own.

Each check's pair from the gates design (Aetf/kluster-ops#917, D§5) is here: a
case it must catch, taken from what slipped, and a case it must pass. The
forge is `memory_forge`'s, which keeps issues, comments, milestones and pull
requests in memory, so a claim's record is written and read back through the
same calls `dispatch` makes of GitHub.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
from memory_forge import MemoryForge

from kluster import conventions
from kluster.scripts.dispatch import audit, brief, claim, filing, ledger, milestones, products, ready, record
from kluster.scripts.dispatch.forge import LEDGER, QUEUE, Comment, ForgeError, Milestone, Pull, PullRequest, Update
from kluster.scripts.dispatch.paths import OwnedPath

GOAL = 'M4 — legacy retirement'
#: The design issue `GOAL` names, and the open review checkpoint of an earlier milestone, which blocks it.
DESIGN, CHECKPOINT = 400, 301
LABELS = ('area/cluster', 'kind/task')
SESSION = 'session-a'
OTHER_SESSION = 'session-b'


@pytest.fixture
def forge() -> MemoryForge:
    """The milestone `GOAL`, whose design is approved and blocked by nothing open, beside one that is still open."""
    forge = MemoryForge()
    for title, names in (('M3 — workload migration', 300), (GOAL, DESIGN)):
        forge.milestones_[title] = Milestone(
            title, open=True, description=f'Its scope.\r\n\r\nDesign: {LEDGER}#{names}\r\n'
        )
        forge.add(names, *LABELS, milestones.APPROVED, title=f'{title} opens with a design', milestone=title)
    forge.add(CHECKPOINT, *LABELS, title='the review checkpoint', milestone='M3 — workload migration')
    return forge


#: The documents whose sections the cases' briefs own, as the dispatcher's checkout holds them.
CHECKOUT = {
    'AGENTS.md': '# Agent notes\n\n## The gate\n\nIt passes.\n\n## Writing the code\n\nTyped.\n',
    'docs/operations.md': """\
# Operations

## 3. Runbooks

-   **§3.5 Rebuild.** The first step.
-   **§3.6 Quorum.** The first step.

## 12. The volumes

### 12.4 A claim that is filling up

1.  Read it.

Then:

1.  Grow it.
""",
    'docs/rules.md': '# Rules\n\n## Prose\n\n### As built\n\nSay what is.\n\n## Code\n\nType it.\n',
}


def _brief(issue: int, *owned: str, role: str = 'builder', **fields: object) -> brief.Brief:
    """A brief file's bytes, read the way `dispatch` reads one; named by a workspace of its role's where none is given."""
    lines = [f'issue: {issue}', f'role: {role}', 'done: The work merges and the gate passes.']
    lines.append('owned: [' + ', '.join(f'"{path}"' for path in owned) + ']')
    if role == 'builder':
        lines.append('closes: true')
    if 'workspace' not in fields and 'branch' not in fields:
        lines.append(f'workspace: {role}-{issue}')
    lines += [f'{key}: {value}' for key, value in fields.items()]
    return brief.read(('---\n' + '\n'.join(lines) + '\n---\n\nThe brief.\n').encode())


def _dispatch(
    issue: int,
    *owned: str,
    role: str = 'builder',
    session: str = SESSION,
    word: str | None = None,
    **fields: object,
) -> claim.Dispatch:
    return claim.Dispatch(brief=_brief(issue, *owned, role=role, **fields), session=session, operator_word=word)


def _refused(forge: MemoryForge, dispatch: claim.Dispatch, number: int) -> set[claim.Precondition]:
    """What refuses the claim; the forge's issues are left exactly as they were."""
    before = {n: (set(i.labels), list(i.comments)) for n, i in forge.issues_.items()}
    with pytest.raises(claim.Refused) as refused:
        _ = claim.claim(forge, dispatch, number, text_of=CHECKOUT.get)
    assert {n: (set(i.labels), list(i.comments)) for n, i in forge.issues_.items()} == before
    return {r.precondition for r in refused.value.refusals}


def _claimed(forge: MemoryForge, dispatch: claim.Dispatch, number: int) -> record.Dispatch:
    """Claim, and the live dispatch of the brief the forge then holds."""
    _ = claim.claim(forge, dispatch, number, text_of=CHECKOUT.get)
    name = record.Name.of(dispatch.brief.front)
    (live,) = [found for found in ledger.claims(forge).live[number] if found.name == name]
    return live


# -- dispatch file -------------------------------------------------------------


def test_filing_refuses_an_issue_with_no_kind_label(forge: MemoryForge) -> None:
    """ops#891–#900 and #902–#909, as first filed (D§5)."""
    before = set(forge.issues_)
    with pytest.raises(filing.FilingRefused):
        _ = filing.file(forge, title='a task', body='', labels=['area/cluster'])
    assert set(forge.issues_) == before


def test_filing_refuses_a_milestone_that_is_not_open(forge: MemoryForge) -> None:
    forge.milestones_[GOAL] = Milestone(GOAL, open=False, description='')
    with pytest.raises(filing.FilingRefused):
        _ = filing.file(forge, title='a task', body='', labels=list(LABELS), milestone=GOAL)


def test_filing_puts_an_issue_on_the_open_milestone_it_is_given(forge: MemoryForge) -> None:
    url = filing.file(forge, title='a task', body='what to do', labels=LABELS, milestone=GOAL)
    filed = forge.issue(int(url.rsplit('/', 1)[1]))
    assert (filed.labels, filed.milestone) == (frozenset(LABELS), GOAL)


def test_an_issue_on_no_milestone_is_filed_and_claimed_and_is_no_finding(forge: MemoryForge) -> None:
    number = int(filing.file(forge, title='a task', body='what to do', labels=LABELS).rsplit('/', 1)[1])
    assert _claimed(forge, _dispatch(number, 'tests/test_one.py'), number).live.session == SESSION
    assert audit.Anomaly.UNLABELED not in {anomaly for anomaly, _ in _found(forge)}


# -- dispatch audit ------------------------------------------------------------


#: A root no directory can stand under, for the cases that judge something else.
NOWHERE = products.Products(Path(os.devnull) / 'dispatch')


def _found(
    forge: MemoryForge, workspaces: Sequence[str] = (), built: products.Products = NOWHERE
) -> set[tuple[audit.Anomaly, str]]:
    return {(f.anomaly, f.about) for f in audit.audit(forge, workspaces, built)}


def test_the_audit_lists_an_open_unlabeled_issue(forge: MemoryForge) -> None:
    forge.add(1, 'area/cluster')
    assert (audit.Anomaly.UNLABELED, '#1') in _found(forge)


def test_the_audit_lists_a_claim_with_no_record(forge: MemoryForge) -> None:
    forge.add(1, *LABELS, ledger.CLAIMED)
    assert (audit.Anomaly.CLAIM_WITHOUT_RECORD, '#1') in _found(forge)


def test_the_audit_lists_the_closed_issues_that_carry_the_claim_label(forge: MemoryForge) -> None:
    """Closed by hand, or by a merge made outside `dispatch merge`, under a live dispatch or none."""
    for number in (1, 2, 3):
        forge.add(number, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py'), 1)
    forge.relabel(2, add=[ledger.CLAIMED])
    for number in (1, 2, 3):
        forge.issues_[number].open = False
    assert _found(forge) == {(audit.Anomaly.CLOSED_CLAIM, '#1'), (audit.Anomaly.CLOSED_CLAIM, '#2')}


def test_the_audit_lists_each_close_out_that_is_owed_and_none_that_is_not(forge: MemoryForge) -> None:
    """The label says it, on a merged pull request and not on an open one.

    The issue the forge closed under its claim is what that close-out ends,
    so it is no finding of its own.
    """
    for number, state in ((1, 'MERGED'), (2, 'OPEN'), (3, 'MERGED')):
        forge.add(number, *LABELS)
        built = _dispatch(number, f'tests/test_{number}.py', workspace=f'b-{number}', branch=f'the-{number}')
        _ = claim.claim(forge, built, number)
        body = f'Closes {LEDGER}#{number}'
        forge.requests[number + 10] = PullRequest(
            number + 10, 'the work', body, state, f'the-{number}', 'a' * 40, '', ()
        )
        forge.issues_[number].open = state == 'OPEN'
    for number in (11, 12):
        forge.label_pull(number, QUEUE)

    found = _found(forge)

    assert [about for anomaly, about in found if anomaly is audit.Anomaly.CLOSE_OUT_OWED] == ['pull request #11']
    assert [about for anomaly, about in found if anomaly is audit.Anomaly.CLOSED_CLAIM] == ['#3']


def _nothing_more(_forge: MemoryForge) -> None:
    pass


def _label_off_by_hand(forge: MemoryForge) -> None:
    forge.relabel(1, remove=[ledger.CLAIMED])


def _landed(forge: MemoryForge) -> None:
    forge.comment(1, ready.Ready(SESSION, 11, 'a' * 40).render())
    _abandoned(forge)


def _abandoned(forge: MemoryForge) -> None:
    _ = claim.abandon(forge, 1, SESSION, None)


def _left_out_and_abandoned(forge: MemoryForge) -> None:
    forge.comment(1, ready.Ready(SESSION, 11, 'a' * 40).render())
    forge.comment(1, ready.left_out(11, 'conflicts with main'))
    _abandoned(forge)


def _requeued_and_landed(forge: MemoryForge) -> None:
    forge.comment(1, ready.Ready(SESSION, 11, 'a' * 40).render())
    forge.comment(1, ready.left_out(11, 'conflicts with main'))
    forge.comment(1, ready.Ready(SESSION, 11, 'a' * 40).render())
    _abandoned(forge)


def _queued_once(forge: MemoryForge) -> None:
    """It was queued and left out, and its review alone has ended."""
    forge.comment(1, ready.Ready(SESSION, 11, 'a' * 40).render())
    _ = claim.claim(forge, _dispatch(1, role='review', pr=11), 1)
    _ = claim.abandon(forge, 1, SESSION, None, 'review-1')


def _renovates(forge: MemoryForge) -> None:
    """Under a description that names an issue of the ledger, which is a stranger's text."""
    forge.requests[11] = dataclasses.replace(forge.requests[11], author=conventions.forge.RENOVATE)


def _queued(forge: MemoryForge) -> None:
    forge.label_pull(11, QUEUE)


@pytest.mark.parametrize(
    ('then', 'left_to_do'),
    [
        pytest.param(_nothing_more, f'`dispatch merge 11 {"a" * 40} --queue`', id='its dispatch is live'),
        pytest.param(_queued_once, '--queue`', id='its dispatch is live, and its review has ended'),
        pytest.param(_label_off_by_hand, 'have it read', id='its claim label came off by hand'),
        pytest.param(_abandoned, 'have it read', id='its dispatch was abandoned'),
        pytest.param(_left_out_and_abandoned, 'have it read', id='its dispatch was left out and abandoned'),
        pytest.param(_landed, None, id='a landing has ended its dispatch'),
        pytest.param(_requeued_and_landed, None, id='it was left out and queued again before landing'),
        pytest.param(_renovates, None, id='a bump'),
        pytest.param(_queued, None, id='its close-out is owed'),
    ],
)
def test_the_audit_lists_a_pull_request_that_merged_past_the_queue(
    forge: MemoryForge, then: Callable[[MemoryForge], None], left_to_do: str | None
) -> None:
    """Merged by `gh pr merge`, or in the forge's UI; and what ends its dispatch, where anything can."""
    forge.add(1, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py', branch='the-1'), 1)
    body = f'Refs {LEDGER}#1'
    forge.requests[11] = PullRequest(11, 'the work', body, 'MERGED', 'the-1', 'a' * 40, '', ())
    then(forge)

    found = [f for f in audit.audit(forge, [], NOWHERE) if f.anomaly is audit.Anomaly.MERGED_PAST_QUEUE]

    assert [f.about for f in found] == ([] if left_to_do is None else ['pull request #11'])
    assert left_to_do is None or left_to_do in found[0].detail


def test_the_audit_lists_a_merged_pull_request_that_no_dispatch_opened(forge: MemoryForge) -> None:
    """The issue's own dispatch is of another branch, and another names no issue at all."""
    forge.add(1, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py', branch='the-1'), 1)
    _ = claim.abandon(forge, 1, SESSION, None)
    for number, body in ((11, f'Refs {LEDGER}#1'), (12, 'A change.')):
        forge.requests[number] = PullRequest(number, 'the work', body, 'MERGED', f'by-{number}', 'a' * 40, '', ())

    found = _found(forge)

    assert {(audit.Anomaly.MERGED_PAST_QUEUE, f'pull request #{number}') for number in (11, 12)} <= found


def test_the_audit_passes_an_alert_with_no_kind_label(forge: MemoryForge) -> None:
    forge.add(1, ledger.ALERT)
    assert not {about for _, about in _found(forge)} & {'#1'}


def test_the_audit_lists_a_workspace_no_live_record_names(forge: MemoryForge) -> None:
    forge.add(1, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py', workspace='b-one'), 1)
    found = _found(forge, ['default', 'b-one', 'b-gone'])
    assert {about for anomaly, about in found if anomaly is audit.Anomaly.WORKSPACE_WITHOUT_RECORD} == {
        'workspace b-gone'
    }


def test_the_audit_lists_a_directory_no_live_dispatch_names(forge: MemoryForge, tmp_path: Path) -> None:
    """A finished dispatch's directory is named, a clone of another repository in it too; a live one's is not.

    The live dispatches are a build and the review of its pull request, which
    stays live until the merge ends it, its workspace long removed.
    """
    forge.add(1, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py', workspace='b-live'), 1)
    _ = claim.claim(forge, _dispatch(1, role='review', workspace='r-live', pr=7), 1)
    built = products.Products(tmp_path)
    for workspace in ('b-live', 'r-live', 'b-done'):
        (built.of(workspace) / 'venv').mkdir(parents=True)
    (built.of('c-done') / 'kluster-code' / '.git').mkdir(parents=True)

    found = _found(forge, ['default', 'b-live'], built)

    assert {about for anomaly, about in found if anomaly is audit.Anomaly.DIRECTORY_WITHOUT_RECORD} == {
        f'directory {tmp_path / "b-done"}',
        f'directory {tmp_path / "c-done"}',
    }


@pytest.mark.parametrize(
    'anomaly',
    [audit.Anomaly.RECORD_UNREADABLE, audit.Anomaly.CLAIM_WITHOUT_RECORD, audit.Anomaly.CLOSED_CLAIM],
    ids=['records-unreadable', 'label-without-record', 'label-without-record-on-a-closed-issue'],
)
def test_the_audit_names_no_directory_while_what_is_live_is_unknown(
    forge: MemoryForge, tmp_path: Path, anomaly: audit.Anomaly
) -> None:
    """A claimed issue whose records do not read, or that has no live dispatch, may hold the directory's dispatch.

    The finding would then carry the command that removes a live dispatch's directory.
    """
    if anomaly is audit.Anomaly.RECORD_UNREADABLE:
        _plant(forge, 30, UNREADABLE['no block'])
    else:
        forge.add(30, *LABELS, ledger.CLAIMED, open_=anomaly is not audit.Anomaly.CLOSED_CLAIM)
    (tmp_path / 'b-30').mkdir()

    found = _found(forge, built=products.Products(tmp_path))

    assert (anomaly, '#30') in found
    assert not [about for listed, about in found if listed is audit.Anomaly.DIRECTORY_WITHOUT_RECORD]


# -- the design a milestone names, and what blocks an issue ----------------------


def _unapproved(forge: MemoryForge) -> None:
    forge.issues_[DESIGN].labels.discard(milestones.APPROVED)


def _blocked(forge: MemoryForge) -> None:
    forge.link(CHECKPOINT, DESIGN)


def _closed_unapproved(forge: MemoryForge) -> None:
    forge.issues_[DESIGN].open = False
    _unapproved(forge)


def _closed_and_blocked(forge: MemoryForge) -> None:
    forge.issues_[DESIGN].open = False
    _blocked(forge)


def _misnamed(forge: MemoryForge) -> None:
    forge.milestones_[GOAL] = Milestone(GOAL, open=True, description=f'Its scope.\nDesign: #{DESIGN}\n')


def _in_bold_and_unapproved(forge: MemoryForge) -> None:
    forge.milestones_[GOAL] = Milestone(GOAL, open=True, description=f'**Design:** {LEDGER}#{DESIGN}\n')
    _unapproved(forge)


def _second_unapproved(forge: MemoryForge) -> None:
    second = DESIGN + 1
    forge.milestones_[GOAL] = Milestone(
        GOAL, open=True, description=f'Design: {LEDGER}#{DESIGN}\nDesign: {LEDGER}#{second}\n'
    )
    forge.add(second, *LABELS)


@pytest.mark.parametrize(
    'waits',
    [
        _unapproved,
        _closed_unapproved,
        _blocked,
        _closed_and_blocked,
        _misnamed,
        _in_bold_and_unapproved,
        _second_unapproved,
    ],
)
def test_a_build_waits_for_its_milestones_design_or_goes_ahead_on_the_operators_word(
    forge: MemoryForge, waits: Callable[[MemoryForge], None]
) -> None:
    waits(forge)
    forge.add(4001, *LABELS, milestone=GOAL)
    assert _refused(forge, _dispatch(4001, 'tests/test_four.py'), 4001) == {claim.Precondition.DESIGN}

    word = 'Go ahead with #4001 while the design is read.'
    waiver = _claimed(forge, _dispatch(4001, 'tests/test_four.py', word=word), 4001).live.waiver
    assert waiver is not None and (waiver.quote, len(waiver.passed)) == (word, 1)
    assert (audit.Anomaly.OPERATOR_WORD, '#4001') in _found(forge)


@pytest.mark.parametrize('open_', [True, False], ids=['open', 'closed'])
def test_a_build_goes_ahead_once_its_design_is_approved_and_nothing_blocks_it(forge: MemoryForge, open_: bool) -> None:
    """Once the checkpoint that blocked the design is closed, though its milestone is open still."""
    _blocked(forge)
    forge.issues_[CHECKPOINT].open = False
    forge.issues_[DESIGN].open = open_
    forge.add(4001, *LABELS, milestone=GOAL)
    assert _claimed(forge, _dispatch(4001, 'tests/test_four.py', word='Go ahead.'), 4001).live.waiver is None


def test_a_design_is_written_while_the_work_before_it_goes_on(forge: MemoryForge) -> None:
    _unapproved(forge)
    _blocked(forge)
    assert _claimed(forge, _dispatch(DESIGN, 'docs/rfc/rfc-099-retirement.md', role='design'), DESIGN)


def test_a_milestone_that_names_no_design_holds_no_build_and_the_claim_says_so(
    forge: MemoryForge, caplog: pytest.LogCaptureFixture
) -> None:
    """Whatever its title says beside that of an open one."""
    forge.milestones_[GOAL] = Milestone(GOAL, open=True, description='Its scope.')
    forge.add(4001, *LABELS, milestone=GOAL)
    with caplog.at_level(logging.INFO):
        assert _claimed(forge, _dispatch(4001, 'tests/test_four.py'), 4001)
    assert f'{GOAL} names no design issue' in caplog.text


def test_a_claim_records_the_open_issues_that_block_its_own_and_goes_ahead(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS, title='the reading')
    forge.add(24, *LABELS, open_=False)
    for blocker in (23, 24):
        forge.link(blocker, 17)
    (blocked,) = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17).live.blockers
    assert '#23' in blocked and 'the reading' in blocked


# -- path overlap --------------------------------------------------------------


def test_a_claim_overlapping_a_live_record_passes_and_records_the_overlap(forge: MemoryForge) -> None:
    """Slices 17 and 23b both owning the placement census (#911): settled at merge (§2 rule 2)."""
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'src/kluster/components/apps/hath/', 'tests/test_apps_placement.py'), 17)
    second = _claimed(forge, _dispatch(23, 'tests/test_apps_placement.py', session=OTHER_SESSION), 23).live
    assert len(second.overlaps) == 1 and '#17' in second.overlaps[0]


def test_two_claims_with_disjoint_paths_both_pass(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'src/kluster/components/apps/hath/', 'docs/operations.md#§3.5'), 17)
    second = _dispatch(23, 'src/kluster/components/apps/qbittorrent/', 'docs/operations.md#§3.6', session=OTHER_SESSION)
    assert _claimed(forge, second, 23).live.overlaps == ()


def test_a_claim_records_a_path_an_open_pull_request_changes(forge: MemoryForge) -> None:
    forge.add(23, *LABELS)
    forge.pulls_.append(
        Pull(number=924, body='Closes Aetf/kluster-ops#24', files=frozenset({'tests/test_apps_hath.py'}), by_bot=False)
    )
    overlaps = _claimed(forge, _dispatch(23, 'tests/test_apps_*.py'), 23).live.overlaps
    assert len(overlaps) == 1 and '#924' in overlaps[0]


@pytest.mark.parametrize(
    ('owned', 'noted'),
    [
        ('docs/operations.md#§3.6', False),
        ('docs/operations.md#§3.5', True),
        ('docs/operations.md#§3', True),
        ('docs/operations.md', True),
    ],
)
def test_an_open_pull_request_is_compared_by_the_sections_its_dispatch_owns(
    forge: MemoryForge, owned: str, noted: bool
) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.5', branch='b-17'), 17)
    forge.pulls_.append(
        Pull(
            number=924,
            body='Closes Aetf/kluster-ops#17',
            files=frozenset({'docs/operations.md', 'tests/test_new.py'}),
            by_bot=False,
            branch='b-17',
        )
    )
    # `tests/test_new.py` is a file its dispatch does not own, so nothing but the file bounds the change to it.
    overlaps = _claimed(forge, _dispatch(23, owned, 'tests/'), 23).live.overlaps
    assert [overlap for overlap in overlaps if '#17' not in overlap] == ['tests/ owns tests/test_new.py, open in #924']
    assert any('#17' in overlap for overlap in overlaps) == noted


def test_an_open_pull_request_is_bounded_by_the_dispatches_of_its_own_issue_alone(forge: MemoryForge) -> None:
    """The pull request's issue has no dispatch, and the section another issue's dispatch owns says nothing of it."""
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.5', branch='b-17'), 17)
    forge.pulls_.append(
        Pull(
            number=924,
            body='Closes Aetf/kluster-ops#24',
            files=frozenset({'docs/operations.md'}),
            by_bot=False,
            branch='b-24',
        )
    )
    overlaps = _claimed(forge, _dispatch(23, 'docs/operations.md#§3.6'), 23).live.overlaps
    assert len(overlaps) == 1 and '#924' in overlaps[0]


def test_an_open_pull_request_whose_dispatch_ended_is_not_bounded_by_a_sibling_dispatch(forge: MemoryForge) -> None:
    """A live dispatch on another branch of the same issue neither bounds nor claims the abandoned dispatch's PR."""
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    forge.add(24, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.5', branch='b-17-old'), 17)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.5', branch='b-17-new'), 17)
    claim.abandon(forge, 17, SESSION, None, dispatch='b-17-old')
    forge.pulls_.append(
        Pull(
            number=924,
            body='Closes Aetf/kluster-ops#17',
            files=frozenset({'docs/operations.md'}),
            by_bot=False,
            branch='b-17-old',
        )
    )

    disjoint = _claimed(forge, _dispatch(23, 'docs/operations.md#§3.6'), 23).live.overlaps
    assert disjoint == ('docs/operations.md#§3.6 owns docs/operations.md, open in #924',)

    overlapping = _claimed(forge, _dispatch(24, 'docs/operations.md#§3.5'), 24).live.overlaps
    (dispatch_note,) = [note for note in overlapping if '#17' in note]
    (pull_note,) = [note for note in overlapping if '#924' in note]
    assert '#924' not in dispatch_note
    assert pull_note == 'docs/operations.md#§3.5 owns docs/operations.md, open in #924'


def test_an_open_pull_request_is_tied_to_the_live_dispatch_naming_its_branch(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.5', 'tests/test_one.py', branch='b-17-a'), 17)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.6', 'tests/test_two.py', branch='b-17-b'), 17)
    forge.pulls_.extend(
        [
            Pull(
                number=924,
                body='Closes Aetf/kluster-ops#17',
                files=frozenset({'docs/operations.md', 'tests/test_one.py'}),
                by_bot=False,
                branch='b-17-a',
            ),
            Pull(
                number=925,
                body='Closes Aetf/kluster-ops#17',
                files=frozenset({'docs/operations.md', 'tests/test_two.py'}),
                by_bot=False,
                branch='b-17-b',
            ),
        ]
    )

    overlaps = _claimed(
        forge, _dispatch(23, 'tests/test_one.py', 'tests/test_two.py', 'docs/operations.md#§12.4'), 23
    ).live.overlaps
    assert not any('docs/operations.md' in note for note in overlaps)
    (first_note,) = [note for note in overlaps if 'tests/test_one.py' in note]
    (second_note,) = [note for note in overlaps if 'tests/test_two.py' in note]
    assert 'open in #924' in first_note and '#925' not in first_note
    assert 'open in #925' in second_note and '#924' not in second_note


def test_a_design_dispatch_naming_pr_bounds_and_annotates_that_pull_request_alone(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    forge.add(24, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.5', role='design', closes='true', pr=924), 17)
    forge.pulls_.extend(
        [
            Pull(
                number=924,
                body='Closes Aetf/kluster-ops#17',
                files=frozenset({'docs/operations.md'}),
                by_bot=False,
                branch='rfc-17',
            ),
            Pull(
                number=925,
                body='Closes Aetf/kluster-ops#17',
                files=frozenset({'docs/operations.md'}),
                by_bot=False,
                branch='other-17',
            ),
        ]
    )

    disjoint = _claimed(forge, _dispatch(23, 'docs/operations.md#§3.6'), 23).live.overlaps
    assert disjoint == ('docs/operations.md#§3.6 owns docs/operations.md, open in #925',)

    overlapping = _claimed(forge, _dispatch(24, 'docs/operations.md#§3.5'), 24).live.overlaps
    (dispatch_note,) = [note for note in overlapping if '#17' in note]
    (pull_note,) = [note for note in overlapping if '#925' in note]
    assert 'open in #924' in dispatch_note and '#925' not in dispatch_note
    assert pull_note == 'docs/operations.md#§3.5 owns docs/operations.md, open in #925'


def test_a_claim_skips_an_open_pull_request_on_its_own_issues_live_branch(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', branch='b-17-a'), 17)
    forge.pulls_.append(
        Pull(number=924, body='Draft work.', files=frozenset({'tests/test_one.py'}), by_bot=False, branch='b-17-a')
    )

    assert _claimed(forge, _dispatch(17, 'tests/test_one.py', branch='b-17-b'), 17).live.overlaps == ()


def test_a_bots_pull_request_holds_no_paths(forge: MemoryForge) -> None:
    forge.add(23, *LABELS)
    forge.pulls_.append(Pull(number=778, body='Update a pin.', files=frozenset({'pyproject.toml'}), by_bot=True))
    assert _claimed(forge, _dispatch(23, 'pyproject.toml'), 23).live.overlaps == ()


def test_a_claim_ends_with_abandon_and_frees_its_paths(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_apps_placement.py'), 17)
    claim.abandon(forge, 17, SESSION, None)
    assert ledger.CLAIMED not in forge.issues_[17].labels
    assert _claimed(forge, _dispatch(23, 'tests/test_apps_placement.py', session=OTHER_SESSION), 23).live.overlaps == ()


def test_amending_a_claim_keeps_each_owned_path_and_overlap_once(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', 'tests/test_two.py'), 17)
    live = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    assert live.owned == (OwnedPath.parse('tests/test_one.py'), OwnedPath.parse('tests/test_two.py'))
    overlaps = _claimed(forge, _dispatch(23, 'tests/test_one.py', session=OTHER_SESSION), 23).live.overlaps
    assert len(overlaps) == 1 and '#17' in overlaps[0]


def test_multiple_live_dispatches_on_one_issue_report_a_shared_overlap_once(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', workspace='builder-17-a'), 17)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', workspace='builder-17-b'), 17)
    overlaps = _claimed(forge, _dispatch(23, 'tests/test_one.py', session=OTHER_SESSION), 23).live.overlaps
    assert len(overlaps) == 1 and '#17' in overlaps[0]


def test_an_overlap_names_the_other_session_and_open_or_queued_pull_requests(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(18, *LABELS)
    forge.add(23, *LABELS)
    forge.add(24, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', branch='b-17'), 17)
    _ = _claimed(forge, _dispatch(18, 'tests/test_bare.py'), 18)
    forge.pulls_.extend(
        [
            Pull(
                number=925,
                body='Closes Aetf/kluster-ops#17',
                files=frozenset({'tests/test_one.py'}),
                by_bot=False,
                branch='b-17',
            ),
            Pull(
                number=920,
                body='Closes Aetf/kluster-ops#17',
                files=frozenset({'tests/test_one.py'}),
                by_bot=False,
                branch='b-17',
            ),
            Pull(
                number=919,
                body='Closes Aetf/kluster-ops#17',
                files=frozenset({'tests/test_one.py'}),
                by_bot=True,
                branch='b-17',
            ),
        ]
    )
    forge.label_pull(920, QUEUE)

    (other_note,) = _claimed(forge, _dispatch(23, 'tests/test_one.py', session=OTHER_SESSION), 23).live.overlaps
    assert f'session {SESSION}' in other_note
    assert 'open in #920, queued' in other_note
    assert 'open in #925' in other_note and 'open in #925, queued' not in other_note
    assert other_note.index('#920') < other_note.index('#925')
    assert '#919' not in other_note

    same = _claimed(forge, _dispatch(24, 'tests/test_one.py', 'tests/test_bare.py', session=SESSION), 24).live.overlaps
    (same_with_prs,) = [note for note in same if '#17' in note]
    (same_bare,) = [note for note in same if '#18' in note]
    assert SESSION not in same_with_prs and 'open in #920, queued' in same_with_prs and 'open in #925' in same_with_prs
    assert SESSION not in same_bare and '(' not in same_bare


def test_a_queued_stranger_pull_request_is_marked_queued(forge: MemoryForge) -> None:
    forge.add(23, *LABELS)
    forge.pulls_.extend(
        [
            Pull(
                number=930,
                body='Closes Aetf/kluster-ops#99',
                files=frozenset({'tests/test_queued.py'}),
                by_bot=False,
                queued=True,
            ),
            Pull(number=931, body='Closes Aetf/kluster-ops#99', files=frozenset({'tests/test_open.py'}), by_bot=False),
        ]
    )
    overlaps = _claimed(forge, _dispatch(23, 'tests/test_queued.py', 'tests/test_open.py'), 23).live.overlaps
    (queued_note,) = [note for note in overlaps if '#930' in note]
    (open_note,) = [note for note in overlaps if '#931' in note]
    assert queued_note.endswith(' (queued)')
    assert 'queued' not in open_note


@pytest.mark.parametrize(
    ('one', 'other', 'overlap'),
    [
        ('tests/test_a.py', 'tests/test_a.py', True),
        ('tests/test_a.py', 'tests/test_b.py', False),
        ('docs/operations.md#§3.5', 'docs/operations.md#§3.6', False),
        ('docs/operations.md#§3.5', 'docs/operations.md', True),
        ('docs/operations.md#§3', 'docs/operations.md#§3.5', True),
        ('docs/operations.md#§3', 'docs/operations.md#§3.5.1', True),
        ('docs/operations.md#§3.5', 'docs/operations.md#§3.50', False),
        ('docs/operations.md#§3.5', 'docs/operations.md#§3.5: the last step', True),
        ('AGENTS.md#The gate', 'AGENTS.md#Environment', True),
        ('src/kluster/components/apps/', 'src/kluster/components/apps/blog/__init__.py', True),
        ('src/kluster/components/apps/blog/', 'src/kluster/components/apps/hath/', False),
        ('tests/test_dispatch_*.py', 'tests/test_dispatch_ledger.py', True),
        ('tests/test_dispatch_*.py', 'tests/test_apps_blog.py', False),
        ('tests/*.py', 'tests/live/test_drill.py', False),
        ('tests/**.py', 'tests/live/test_drill.py', True),
        ('tests/test_d*', 'tests/test_dispatch_*.py', True),
        ('tests/test_a*.py', 'tests/test_b*.py', False),
        ('src/kluster/scripts/dispatch', 'src/kluster/scripts/dispatch/claim.py', True),
        ('src/kluster/scripts/dispatch', 'src/kluster/scripts/dispatch_other.py', False),
        ('tests/*', 'tests/live', True),
        ('tests/*.py', 'tests/live', False),
        ('src/kluster/scripts/', 'src/kluster/scripts/*.py', True),
        ('src/kluster/scripts/dispatch/', 'src/kluster/scripts/*.py', False),
    ],
)
def test_two_owned_paths_overlap_exactly_when_they_can_touch_one_file(one: str, other: str, overlap: bool) -> None:
    a, b = OwnedPath.parse(one), OwnedPath.parse(other)
    assert (a.overlaps(b), b.overlaps(a)) == (overlap, overlap)


@pytest.mark.parametrize(
    ('one', 'other', 'overlap'),
    [
        ('Prose', 'As built', True),
        ('Prose', 'Code', False),
        ('Code', 'As built', False),
        ('Code', 'A section since renamed', True),
    ],
)
def test_sections_named_by_a_heading_overlap_where_they_share_a_line(one: str, other: str, overlap: bool) -> None:
    a, b = OwnedPath.parse(f'docs/rules.md#{one}'), OwnedPath.parse(f'docs/rules.md#{other}')
    assert (a.overlaps(b, CHECKOUT.get), b.overlaps(a, CHECKOUT.get)) == (overlap, overlap)


# -- the sections a brief owns -------------------------------------------------


@pytest.mark.parametrize(
    ('owned', 'suggests'),
    [
        ('docs/operations.md#§3.99', None),
        ('docs/a-document-to-come.md#§1', None),
        ('docs/operations.md#§12.4: the answer to a claim that fills', '`docs/operations.md#§12.4`'),
        ('docs/operations.md#§12.4 A claim that is filling up', '`docs/operations.md#§12.4`'),
        ('docs/operations.md#§12.4.1', None),
        ('docs/operations.md#§12.4.1: read it', None),
    ],
)
def test_a_claim_refuses_a_section_its_file_does_not_hold_once_and_says_what_to_own(
    forge: MemoryForge, owned: str, suggests: str | None
) -> None:
    forge.add(17, *LABELS)
    dispatch = _dispatch(17, 'docs/operations.md#§3.5', owned)
    verdict = claim.check(forge, dispatch, 17, CHECKOUT.get)
    assert [r.precondition for r in verdict.refusals] == [claim.Precondition.SECTION]
    assert verdict.refusals[0].detail.startswith(f'{owned}: ')
    if suggests is not None:
        assert suggests in verdict.refusals[0].detail


def test_a_record_naming_a_section_no_claim_would_take_still_reads(forge: MemoryForge) -> None:
    """Its section meets every other of the file whose place its words do not settle."""
    owned = ['docs/operations.md#§12.4: the answer to a claim that fills']
    _plant(forge, 30, _block({'event': 'claim', 'session': SESSION, 'front': {**RECORDED, 'owned': owned}}))
    forge.add(23, *LABELS)
    overlaps = _claimed(forge, _dispatch(23, 'docs/operations.md#§12.4'), 23).live.overlaps
    assert len(overlaps) == 1 and '#30' in overlaps[0]


# -- shared files settle at merge ----------------------------------------------


def test_a_claim_on_shared_files_records_overlap_without_refusing(forge: MemoryForge) -> None:
    forge.add(23, *LABELS)
    forge.pulls_.append(
        Pull(number=931, body='Closes Aetf/kluster-ops#930', files=frozenset({'AGENTS.md'}), by_bot=False)
    )
    overlaps = _claimed(forge, _dispatch(23, 'AGENTS.md'), 23).live.overlaps
    assert overlaps == ('AGENTS.md owns AGENTS.md, open in #931',)


# -- the claim itself ----------------------------------------------------------


def test_a_claim_refuses_an_issue_another_dispatcher_holds(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    assert _refused(forge, _dispatch(17, 'tests/test_two.py', session=OTHER_SESSION), 17) == {
        claim.Precondition.CLAIMED
    }


def test_a_claim_refuses_a_claim_label_with_no_record(forge: MemoryForge) -> None:
    forge.add(17, *LABELS, ledger.CLAIMED)
    assert _refused(forge, _dispatch(17, 'tests/test_one.py'), 17) == {claim.Precondition.CLAIMED}


def test_a_claim_refuses_an_issue_lacking_its_labels(forge: MemoryForge) -> None:
    forge.add(17)
    assert _refused(forge, _dispatch(17, 'tests/test_one.py'), 17) == {claim.Precondition.UNLABELED}


def test_a_claim_refuses_a_brief_that_names_another_issue(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    assert _refused(forge, _dispatch(18, 'tests/test_one.py'), 17) == {claim.Precondition.BRIEF_ISSUE}


def test_a_claim_refuses_an_rfc_slice_whose_issue_title_does_not_lead_with_it(forge: MemoryForge) -> None:
    forge.add(17, *LABELS, title='hath: the component')
    assert _refused(forge, _dispatch(17, 'tests/test_one.py', rfc='rfc-008 slice 17'), 17) == {
        claim.Precondition.RFC_TITLE
    }


def test_an_rfc_slice_whose_issue_title_leads_with_it_passes(forge: MemoryForge) -> None:
    forge.add(17, *LABELS, title='rfc-008 slice 17: hath')
    assert _claimed(forge, _dispatch(17, 'tests/test_one.py', rfc='rfc-008 slice 17'), 17)


def test_a_review_is_recorded_under_the_build_claim_this_session_holds(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    review = _claimed(forge, _dispatch(17, role='review', pr=924), 17)
    assert review.front.role is brief.Role.REVIEW
    assert [path for d in ledger.claims(forge).live[17] for path in d.owned] == [OwnedPath.parse('tests/test_one.py')]


def test_a_review_refuses_an_issue_no_claim_of_this_session_holds(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    assert _refused(forge, _dispatch(17, role='review', pr=924), 17) == {claim.Precondition.NOT_HELD}


def test_abandoning_another_sessions_claim_takes_the_operators_word(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    with pytest.raises(claim.Refused):
        claim.abandon(forge, 17, OTHER_SESSION, None, now=forge.clock.now)
    claim.abandon(forge, 17, OTHER_SESSION, 'That session died; end its claim.')
    assert ledger.claims(forge).live == {}


def test_a_claim_label_with_no_record_is_ended_on_the_operators_word_and_claimed_afresh(forge: MemoryForge) -> None:
    forge.add(17, *LABELS, ledger.CLAIMED)
    with pytest.raises(claim.Refused):
        claim.abandon(forge, 17, SESSION, None)
    claim.abandon(forge, 17, SESSION, 'Its dispatcher wrote no record; end it.')
    assert _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17).live.session == SESSION
    assert ledger.CLAIMED in forge.issues_[17].labels


# -- a session that builds -----------------------------------------------------


def _says(forge: MemoryForge, dispatch: claim.Dispatch, number: int) -> str:
    """What the one refusal of the claim says."""
    with pytest.raises(claim.Refused) as refused:
        _ = claim.claim(forge, dispatch, number, text_of=CHECKOUT.get)
    (refusal,) = refused.value.refusals
    return refusal.detail


@pytest.mark.parametrize('role', ['builder', 'design'])
def test_a_session_that_builds_is_refused_a_second_issue(forge: MemoryForge, role: str) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', session_builds='true'), 17)
    second = _dispatch(23, 'tests/test_two.py', role=role)
    assert _refused(forge, second, 23) == {claim.Precondition.SESSION_BUILDS}
    assert '#17' in _says(forge, second, 23)
    assert _claimed(forge, dataclasses.replace(second, session=OTHER_SESSION), 23)
    _ = claim.abandon(forge, 17, SESSION, None)
    _ = claim.abandon(forge, 23, OTHER_SESSION, None)
    assert _claimed(forge, second, 23)


def test_a_session_that_holds_an_issue_builds_no_other_itself(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    itself = _dispatch(23, 'tests/test_two.py', session_builds='true')
    assert _refused(forge, itself, 23) == {claim.Precondition.SESSION_BUILDS}
    assert '#17' in _says(forge, itself, 23)
    assert _claimed(forge, _dispatch(23, 'tests/test_two.py'), 23)


def test_a_session_that_builds_claims_its_own_issue_again_and_the_review_of_it(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', session_builds='true'), 17)
    assert len(_claimed(forge, _dispatch(17, 'tests/', session_builds='true'), 17).records) == 2
    assert _claimed(forge, _dispatch(17, role='review', pr=924), 17).front.role is brief.Role.REVIEW


@pytest.mark.parametrize('role', ['design', 'review'])
def test_only_a_builders_brief_says_that_the_session_builds(role: str) -> None:
    with pytest.raises(brief.BriefRefused, match='`session_builds`'):
        _ = _brief(17, role=role, pr=924, closes='true', session_builds='true')


# -- the front matter ----------------------------------------------------------


@pytest.mark.parametrize('missing', ['issue', 'role', 'done', 'owned', 'closes'])
def test_a_builder_brief_lacking_a_field_is_refused(missing: str) -> None:
    fields = {'issue': '17', 'role': 'builder', 'done': 'It merges.', 'owned': '[tests/test_one.py]', 'closes': 'true'}
    del fields[missing]
    text = '---\n' + ''.join(f'{key}: {value}\n' for key, value in fields.items()) + '---\n'
    with pytest.raises(brief.BriefRefused):
        _ = brief.read(text.encode())


@pytest.mark.parametrize(
    ('written', 'read'),
    [
        pytest.param('done: It merges, as #931 and #938 did.', None, id='cut on its line'),
        pytest.param('done: It merges once\n  ops issue #938 lands.', None, id='cut on a wrapped line'),
        pytest.param('done:\n  It merges, see #938.', None, id='cut on a line below its key'),
        pytest.param('done: "It merges, as #931 and #938 did."', 'It merges, as #931 and #938 did.', id='quoted'),
        pytest.param(
            'done: It merges, as Aetf/kluster#931 did.', 'It merges, as Aetf/kluster#931 did.', id='a reference'
        ),
        pytest.param('done: It merges.\n# a note on the line below', 'It merges.', id='a full-line comment'),
        pytest.param('done: It merges.\n\n# a note after a blank line', 'It merges.', id='a comment after a blank'),
    ],
)
def test_a_done_a_comment_cuts_short_is_refused(written: str, read: str | None) -> None:
    """Comments on the other fields, as §1's example writes them, are no part of what is refused."""
    text = (
        '---\nissue: 17   # the issue\nrole: builder  # builder | design | review\n'
        f'{written}\nowned: [tests/test_one.py]\ncloses: true\n---\n'
    )
    if read is None:
        with pytest.raises(brief.BriefRefused, match='quote the value'):
            _ = brief.read(text.encode())
    else:
        assert brief.read(text.encode()).front.done == read


def test_a_brief_with_no_front_matter_is_refused() -> None:
    with pytest.raises(brief.BriefRefused):
        _ = brief.read(b'# Builder brief\n\nissue: 17\n')


# -- a run of records ----------------------------------------------------------


@dataclass
class FlakyForge(MemoryForge):
    """A forge whose next `comment` fails, the way a dropped API call does."""

    fail_next: bool = True

    def comment(self, number: int, body: str) -> None:
        if self.fail_next:
            self.fail_next = False
            raise ForgeError('Post "https://api.github.com/repos/Aetf/kluster-ops/issues/17/comments": unexpected EOF')
        super().comment(number, body)


def test_a_claim_whose_record_failed_to_post_is_retried_by_its_own_session() -> None:
    forge = FlakyForge()
    forge.add(17, *LABELS)
    with pytest.raises(ForgeError):
        _ = claim.claim(forge, _dispatch(17, 'tests/test_one.py'), 17)
    assert _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17).live.session == SESSION


def test_a_claim_after_its_label_came_off_by_hand_starts_a_new_run(forge: MemoryForge) -> None:
    """A merge takes `in-flight` off by hand, with no `end` record (dispatch.md §4)."""
    forge.add(17, *LABELS)
    forge.add(23, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_old.py'), 17)
    forge.issues_[17].labels.discard(ledger.CLAIMED)
    again = _claimed(forge, _dispatch(17, 'tests/test_new.py', session=OTHER_SESSION), 17)
    assert again.owned == (OwnedPath.parse('tests/test_new.py'),)
    assert _claimed(forge, _dispatch(23, 'tests/test_old.py'), 23).live.overlaps == ()


def test_a_brief_claimed_again_after_an_edit_amends_its_dispatch(forge: MemoryForge) -> None:
    """The same workspace and branch are the same dispatch, whatever else the brief now says."""
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', workspace='b-one', branch='b-one-work'), 17)
    edited = _dispatch(17, 'tests/test_one.py', 'tests/test_two.py', workspace='b-one', branch='b-one-work')
    _ = claim.claim(forge, edited, 17)
    (live,) = ledger.claims(forge).live[17]
    assert (len(live.records), live.live.brief) == (2, edited.brief.sha256)


def test_a_brief_naming_neither_a_workspace_nor_a_branch_is_refused(forge: MemoryForge) -> None:
    """Its dispatch would have no name to be amended or ended by alone."""
    forge.add(17, *LABELS)
    assert _refused(forge, _dispatch(17, 'tests/test_one.py', workspace='null'), 17) == {claim.Precondition.UNNAMED}


def test_abandoning_a_named_dispatch_ends_it_alone(forge: MemoryForge) -> None:
    """A dispatch with no pull request of its own, a design or a builder that died, ends beside the issue's others."""
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'docs/rfc/rfc-099-x.md', role='design', workspace='dispatcher'), 17)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', workspace='b-one', branch='b-one-work'), 17)
    with pytest.raises(claim.Refused):
        _ = claim.abandon(forge, 17, SESSION, None, 'b-gone')
    abandoned = claim.abandon(forge, 17, SESSION, None, 'dispatcher')
    assert [name.workspace for name in abandoned.ended] == ['dispatcher']
    standing = [d.name.workspace for d in abandoned.standing]
    assert standing == [d.name.workspace for d in ledger.claims(forge).live[17]] == ['b-one']
    assert ledger.CLAIMED in forge.issues_[17].labels
    assert claim.abandon(forge, 17, SESSION, None, 'b-one-work').standing == ()
    assert ledger.CLAIMED not in forge.issues_[17].labels


def test_an_end_naming_no_dispatch_ends_every_dispatch_live_at_it(forge: MemoryForge) -> None:
    """An `end` written before an `end` named what it ends, as `dispatch abandon` and `merge` wrote it."""
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', workspace='b-one', branch='b-one-work'), 17)
    _ = _claimed(forge, _dispatch(17, 'tests/test_two.py', workspace='b-two', branch='b-two-work'), 17)
    forge.comment(17, _block({'version': 1, 'event': 'end', 'session': SESSION}))
    assert ledger.claims(forge).live[17] == ()


def test_a_record_another_account_wrote_is_not_read(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    foreign = record.Record(event=record.Event.END, session=OTHER_SESSION).render()
    forge.write(LEDGER, 17, foreign, author='somebody-else')
    (live,) = ledger.claims(forge).live[17]
    assert live.owned == (OwnedPath.parse('tests/test_one.py'),)


def _plant(forge: MemoryForge, number: int, body: str) -> None:
    forge.add(number, *LABELS, ledger.CLAIMED)
    forge.comment(number, body)


def _block(data: dict[str, object]) -> str:
    return f'{record.HEADING}\n\n```json\n{json.dumps(data)}\n```\n'


#: A claim record that reads, but for what a case writes after its block.
READABLE = _block(
    {
        'event': 'claim',
        'session': SESSION,
        'front': {'issue': 30, 'role': 'builder', 'done': 'It merges.', 'owned': ['a.py']},
    }
)

UNREADABLE = {
    'text after the block': f'{READABLE}\n---\nand a line of its own\n',
    'the attribution twice': f'{READABLE}\n{record.ATTRIBUTION}\n\n{record.ATTRIBUTION}',
    'no block': f'{record.HEADING}\n\nquoted in a review, the block left out',
    'another issue': _block(
        {'event': 'claim', 'session': SESSION, 'front': {'issue': 31, 'role': 'builder', 'owned': ['a.py']}}
    ),
    'newer version': _block({'version': record.VERSION + 1, 'event': 'claim', 'session': SESSION}),
}


@pytest.mark.parametrize('body', UNREADABLE.values(), ids=UNREADABLE.keys())
def test_an_unreadable_record_refuses_its_own_issue_and_passes_an_unrelated_claim(
    forge: MemoryForge, body: str
) -> None:
    _plant(forge, 30, body)
    forge.add(23, *LABELS)
    assert _claimed(forge, _dispatch(23, 'tests/test_x.py'), 23).live.session == SESSION
    assert _refused(forge, _dispatch(30, 'tests/test_y.py'), 30) == {claim.Precondition.RECORD_UNREADABLE}
    assert ledger.claims(forge).unreadable.keys() == {30}


#: A claim record's front matter as the live ledger's records carry it: every field `FrontMatter.as_json` writes.
RECORDED: dict[str, object] = {
    'issue': 30,
    'role': 'builder',
    'done': 'It merges.',
    'owned': ['tests/test_y.py'],
    'closes': True,
    'rfc': None,
    'workspace': 'b-30',
    'branch': 'b-30',
    'pr': None,
    'session_builds': False,
}


@pytest.mark.parametrize(
    'front',
    [{**RECORDED, 'a_later_field': 'x'}, {**RECORDED, 'closes': None, 'rfc': 'an earlier slice name'}],
    ids=['a field this reader does not know', 'rules a brief is held to'],
)
def test_a_record_an_earlier_reader_wrote_reads(forge: MemoryForge, front: dict[str, object]) -> None:
    """A record is read as it was written, whatever a later reader refuses in a brief."""
    with pytest.raises(brief.BriefRefused):
        _ = brief.front_matter(front)
    block = {'version': record.VERSION, 'event': 'claim', 'session': SESSION, 'start': True, 'brief': '0' * 64}
    _plant(forge, 30, _block({**block, 'front': front}))
    (live,) = ledger.claims(forge).live[30]
    assert (live.front.done, live.owned) == ('It merges.', (OwnedPath.parse('tests/test_y.py'),))


# -- the rest of the audit -----------------------------------------------------


def test_the_audit_lists_an_issue_in_two_decision_states(forge: MemoryForge) -> None:
    forge.add(1, *LABELS, 'decision/pending', 'decision/lgtm')
    assert (audit.Anomaly.TWO_DECISIONS, '#1') in _found(forge)


def test_the_audit_lists_a_claimed_build_with_no_open_pull_request_and_when_it_was_pushed(
    forge: MemoryForge, tmp_path: Path
) -> None:
    forge.add(1, *LABELS)
    forge.add(2, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py', branch='b-one'), 1)
    _ = claim.claim(forge, _dispatch(2, 'tests/test_two.py'), 2)
    forge.pulls_.append(Pull(number=9, body='Closes Aetf/kluster-ops#2', files=frozenset(), by_bot=False))
    forge.moves['b-one'] = [Update('a' * 40, 'b' * 40, forge.clock.now, mine=True)]
    [found] = [
        finding
        for finding in audit.audit(forge, [], products.Products(tmp_path))
        if finding.anomaly is audit.Anomaly.CLAIM_WITHOUT_PULL
    ]
    assert found.about == '#1'
    assert f'{forge.clock.now:%Y-%m-%d %H:%M}' in found.detail


def test_the_audit_lists_a_pull_request_naming_no_ledger_issue_and_passes_a_bots(forge: MemoryForge) -> None:
    forge.pulls_ += [
        Pull(number=9, body='A change.', files=frozenset(), by_bot=False),
        Pull(number=10, body='Update a pin.', files=frozenset(), by_bot=True),
    ]
    found = {about for anomaly, about in _found(forge) if anomaly is audit.Anomaly.PULL_WITHOUT_ISSUE}
    assert found == {'pull request #9'}


@pytest.mark.parametrize(
    'line',
    [
        'Closes Aetf/kluster-ops#17',
        'Closes: Aetf/kluster-ops#17',
        'fixes Aetf/kluster-ops#17',
        'Resolved: Aetf/kluster-ops#17',
        'Refs Aetf/kluster-ops#17',
    ],
)
def test_a_pull_request_names_its_issue_in_every_form_github_reads(line: str) -> None:
    assert ledger.references(f'A change.\n\n{line}\n') == {17}


def test_the_audit_names_the_issue_whose_record_does_not_read(forge: MemoryForge) -> None:
    _plant(forge, 30, UNREADABLE['no block'])
    assert (audit.Anomaly.RECORD_UNREADABLE, '#30') in _found(forge)


# -- claims whose paths cannot be read -----------------------------------------


@pytest.mark.parametrize('body', [UNREADABLE['newer version'], None], ids=['unreadable record', 'no record'])
def test_a_claim_notes_a_claimed_issue_whose_paths_cannot_be_read(forge: MemoryForge, body: str | None) -> None:
    if body is None:
        forge.add(30, *LABELS, ledger.CLAIMED)
    else:
        _plant(forge, 30, body)
    forge.add(23, *LABELS)
    assert _claimed(forge, _dispatch(23, 'AGENTS.md'), 23).live.overlaps == ("#30's paths are unknown",)


@pytest.mark.parametrize('body', UNREADABLE.values(), ids=UNREADABLE.keys())
def test_an_unreadable_records_refusal_names_its_issue(forge: MemoryForge, body: str) -> None:
    _plant(forge, 30, body)
    with pytest.raises(claim.Refused) as refused:
        _ = claim.claim(forge, _dispatch(30, 'tests/test_y.py'), 30)
    assert all('#30' in r.detail for r in refused.value.refusals)


QUOTE = 'Go ahead.\nOn both counts.'
#: A `done` sentence that carries a block of its own, ahead of the record's.
FORGED = 'It merges.\n```json\n{"event": "end", "session": "forged"}\n```'


def test_a_record_reads_its_own_block_and_quotes_every_line_of_the_word() -> None:
    front = dataclasses.replace(_brief(17, 'tests/test_one.py').front, done=FORGED)
    written = record.Record(
        event=record.Event.CLAIM,
        session=SESSION,
        front=front,
        waiver=record.Waiver(quote=QUOTE, passed=('the design issue #100 is not approved',)),
    ).render()
    assert '\n```json\n{"event": "end"' in written, 'the forged block stands where a block is read'
    read = record.parse(17, Comment(written, mine=True))
    assert read is not None and (read.event, read.session) == (record.Event.CLAIM, SESSION)
    quoted = [line for line in written.splitlines() if line.startswith('> ')]
    assert [line.removeprefix('> ') for line in quoted] == QUOTE.splitlines()


# -- the operator's word, and line endings ---------------------------------------


@pytest.mark.parametrize('word', ['', '   ', '\n\t'], ids=['empty', 'spaces', 'whitespace'])
def test_a_blank_operators_word_is_refused_wherever_it_is_taken(forge: MemoryForge, word: str) -> None:
    """An unset shell variable, `--operator-word "$WORD"`, would pass a gate and leave no quote."""
    forge.add(17, *LABELS, ledger.CLAIMED)
    with pytest.raises(claim.WordRefused):
        _ = _dispatch(903, 'tests/test_three.py', word=word)
    with pytest.raises(claim.WordRefused):
        claim.abandon(forge, 17, SESSION, word)
    assert ledger.CLAIMED in forge.issues_[17].labels and not forge.issues_[17].comments


def test_a_record_a_cloud_sessions_proxy_ended_with_its_attribution_reads(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    (written,) = forge.thread(17)
    forge.amend(written.id, f'{written.body}\n\n{record.ATTRIBUTION}')
    (live,) = ledger.claims(forge).live[17]
    assert live.owned == (OwnedPath.parse('tests/test_one.py'),)


def test_a_record_saved_with_crlf_line_endings_reads(forge: MemoryForge) -> None:
    forge.add(17, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    (written,) = forge.thread(17)
    forge.amend(written.id, written.body.replace('\n', '\r\n'))
    (live,) = ledger.claims(forge).live[17]
    assert live.owned == (OwnedPath.parse('tests/test_one.py'),)


# -- issue-only designs left live ----------------------------------------------


def test_the_audit_lists_a_posted_issue_design_left_live_even_beside_a_builder(forge: MemoryForge) -> None:
    for number in (1, 2, 3):
        forge.add(number, *LABELS)
        _ = claim.claim(forge, _dispatch(number, role='design', workspace=f'd-{number}'), number)

    forge.clock.now += timedelta(minutes=10)
    forge.comment(1, '# Design: standalone\n\nProposal.')
    posted_1 = f'{forge.clock.now:%Y-%m-%d %H:%M} UTC'

    forge.clock.now += timedelta(minutes=5)
    forge.comment(2, '## Design\n\nSlices.')
    posted_2 = f'{forge.clock.now:%Y-%m-%d %H:%M} UTC'
    _ = claim.claim(forge, _dispatch(2, 'tests/test_two.py', workspace='b-2', branch='b-2-work'), 2)

    forge.clock.now += timedelta(minutes=5)
    forge.comment(3, '# Design: first cut\n\nDraft.')
    forge.clock.now += timedelta(minutes=5)
    forge.comment(3, '## Design (revised)\n\nFinal.')
    posted_3 = f'{forge.clock.now:%Y-%m-%d %H:%M} UTC'
    _ = claim.claim(forge, _dispatch(3, 'tests/test_three.py', workspace='b-3', branch='b-3-work'), 3)
    forge.pulls_.append(Pull(number=99, body=f'Closes {LEDGER}#3', files=frozenset(), by_bot=False))

    findings = audit.audit(forge, [], NOWHERE)
    designs = {f.about: f.detail for f in findings if f.anomaly is audit.Anomaly.DESIGN_LEFT_LIVE}

    assert set(designs) == {'#1', '#2', '#3'}
    for number, when in ((1, posted_1), (2, posted_2), (3, posted_3)):
        detail = designs[f'#{number}']
        assert f'workspace d-{number}' in detail
        assert f'session {SESSION}' in detail
        assert when in detail
        assert f"`dispatch abandon {number} --dispatch 'workspace d-{number}'`" in detail
    assert (audit.Anomaly.CLAIM_WITHOUT_PULL, '#2') in {(f.anomaly, f.about) for f in findings}


def _in_progress_design(forge: MemoryForge) -> None:
    _ = claim.claim(forge, _dispatch(1, role='design', workspace='d-1'), 1)
    forge.comment(1, 'Still thinking through options.')


def _amended_after_posting(forge: MemoryForge) -> None:
    _ = claim.claim(forge, _dispatch(1, role='design', workspace='d-1'), 1)
    forge.comment(1, '# Design: round 1')
    _ = claim.claim(forge, _dispatch(1, role='design', workspace='d-1'), 1)


def _posted_design(forge: MemoryForge) -> None:
    _ = claim.claim(forge, _dispatch(1, role='design', workspace='d-1'), 1)
    forge.comment(1, '# Design: proposal')


def _waiting_design(label: str) -> Callable[[MemoryForge], None]:
    def arrange(forge: MemoryForge) -> None:
        _posted_design(forge)
        forge.relabel(1, add=[label])

    return arrange


def _closed_design(forge: MemoryForge) -> None:
    _posted_design(forge)
    forge.issues_[1].open = False


def _closing_design(forge: MemoryForge) -> None:
    _posted_design(forge)
    forge.requests[11] = PullRequest(11, 'work', f'Closes {LEDGER}#1', 'MERGED', 'b-1', 'a' * 40, '', ())
    forge.label_pull(11, QUEUE)


def _branch_design(forge: MemoryForge) -> None:
    _ = claim.claim(forge, _dispatch(1, 'docs/rfc/rfc-099.md', role='design', closes='false', branch='d-1-rfc'), 1)
    forge.comment(1, '# Design: note')


def _pr_design(forge: MemoryForge) -> None:
    _ = claim.claim(
        forge,
        _dispatch(1, 'docs/rfc/rfc-099.md', role='design', closes='false', workspace='d-1', pr=77),
        1,
    )
    forge.comment(1, '# Design: note')


def _branchless_builder(forge: MemoryForge) -> None:
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py', workspace='b-1'), 1)
    forge.comment(1, '# Design: note')


_NON_LEFT_LIVE_DESIGNS: dict[str, Callable[[MemoryForge], None]] = {
    'in-progress': _in_progress_design,
    'amended-after-posting': _amended_after_posting,
    'decision-pending': _waiting_design('decision/pending'),
    'operator-action': _waiting_design('operator/action'),
    'closed-issue': _closed_design,
    'closing-issue': _closing_design,
    'branch-design': _branch_design,
    'pr-design': _pr_design,
    'builder-without-a-branch': _branchless_builder,
}


@pytest.mark.parametrize('arrange', _NON_LEFT_LIVE_DESIGNS.values(), ids=_NON_LEFT_LIVE_DESIGNS)
def test_the_audit_passes_designs_that_are_active_waiting_closed_or_open_a_pull_request(
    forge: MemoryForge, arrange: Callable[[MemoryForge], None]
) -> None:
    forge.add(1, *LABELS)
    arrange(forge)

    assert not [f for f in audit.audit(forge, [], NOWHERE) if f.anomaly is audit.Anomaly.DESIGN_LEFT_LIVE]
