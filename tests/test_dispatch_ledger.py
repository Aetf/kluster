"""`dispatch file`, `claim`, `abandon` and `audit`, against a forge of the cases' own.

Each check's pair from the gates design (Aetf/kluster-ops#917, D§5) is here: a
case it must catch, taken from what slipped, and a case it must pass. The
forge is `memory_forge`'s, which keeps issues, comments, milestones and pull
requests in memory, so a claim's record is written and read back through the
same calls `dispatch` makes of GitHub. The serialized set is read from this
checkout's AGENTS.md, the statement `dispatch` reads.
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from memory_forge import MemoryForge

from kluster.scripts.dispatch import audit, brief, claim, filing, ledger, milestones, record, serialized
from kluster.scripts.dispatch.claim import Precondition
from kluster.scripts.dispatch.forge import LEDGER, QUEUE, Comment, ForgeError, Milestone, Pull, PullRequest
from kluster.scripts.dispatch.paths import OwnedPath
from kluster.scripts.dispatch.products import Products

M1 = 'M1 — bring-up'
M2 = 'M2 — platform'
M3 = 'M3 — workload migration'
M4 = 'M4 — legacy retirement'
PARALLEL = 'Parallel — non-blocking'
LABELS = ('area/cluster', 'kind/task')
SESSION = 'session-a'
OTHER_SESSION = 'session-b'


def _phase(forge: MemoryForge, title: str, design: int, *, closed: bool) -> None:
    """A phase whose design issue `design` is closed; formally closed, with its checkpoint, when `closed`."""
    forge.milestones_[title] = Milestone(
        title, open=not closed, description=f'Its scope.\n\nDesign: Aetf/kluster-ops#{design}\n'
    )
    forge.add(design, title, *LABELS, title=f'{title} design', open_=False)
    if closed:
        forge.add(
            design + 1,
            title,
            *LABELS,
            milestones.CHECKPOINT,
            milestones.APPROVED,
            title=f'{title[:2]} review checkpoint: audit',
            open_=False,
        )


@pytest.fixture
def forge() -> MemoryForge:
    """The phases M1–M4 open with their designs approved, and `Parallel`."""
    forge = MemoryForge()
    for title, design in ((M1, 100), (M2, 200), (M3, 300), (M4, 400)):
        _phase(forge, title, design, closed=False)
    forge.milestones_[PARALLEL] = Milestone(PARALLEL, open=True, description='Beside the mainline.')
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


def _refused(forge: MemoryForge, dispatch: claim.Dispatch, number: int) -> set[Precondition]:
    """What refuses the claim; the forge's issues are left exactly as they were."""
    before = {n: (set(i.labels), list(i.comments)) for n, i in forge.issues_.items()}
    with pytest.raises(claim.Refused) as refused:
        _ = claim.claim(forge, dispatch, number, serialized.read(), text_of=CHECKOUT.get)
    assert {n: (set(i.labels), list(i.comments)) for n, i in forge.issues_.items()} == before
    return {r.precondition for r in refused.value.refusals}


def _claimed(forge: MemoryForge, dispatch: claim.Dispatch, number: int) -> record.Dispatch:
    """Claim, and the live dispatch of the brief the forge then holds."""
    _ = claim.claim(forge, dispatch, number, serialized.read(), text_of=CHECKOUT.get)
    name = record.Name.of(dispatch.brief.front)
    (live,) = [found for found in ledger.claims(forge).live[number] if found.name == name]
    return live


# -- dispatch file -------------------------------------------------------------


def test_filing_refuses_an_issue_with_no_kind_label(forge: MemoryForge) -> None:
    """ops#891–#900 and #902–#909, as first filed (D§5)."""
    before = set(forge.issues_)
    with pytest.raises(filing.FilingRefused):
        _ = filing.file(forge, title='a task', body='', labels=['area/cluster'], milestone=PARALLEL)
    assert set(forge.issues_) == before


def test_filing_refuses_a_milestone_that_is_not_open(forge: MemoryForge) -> None:
    forge.milestones_[M1] = Milestone(M1, open=False, description='')
    with pytest.raises(filing.FilingRefused):
        _ = filing.file(forge, title='a task', body='', labels=list(LABELS), milestone=M1)


def test_filing_files_an_issue_carrying_area_kind_and_a_milestone(forge: MemoryForge) -> None:
    url = filing.file(forge, title='a task', body='what to do', labels=list(LABELS), milestone=PARALLEL)
    filed = forge.issue(int(url.rsplit('/', 1)[1]))
    assert (filed.labels, filed.milestone) == (frozenset(LABELS), PARALLEL)
    assert not ledger.missing(filed.labels, filed.milestone)


# -- dispatch audit ------------------------------------------------------------


#: A root no directory can stand under, for the cases that judge something else.
NOWHERE = Products(Path(os.devnull) / 'dispatch')


def _found(
    forge: MemoryForge, workspaces: Sequence[str] = (), built: Products = NOWHERE
) -> set[tuple[audit.Anomaly, str]]:
    return {(f.anomaly, f.about) for f in audit.audit(forge, workspaces, built)}


def test_the_audit_lists_an_open_unlabeled_issue(forge: MemoryForge) -> None:
    forge.add(1, PARALLEL, 'area/cluster')
    assert (audit.Anomaly.UNLABELED, '#1') in _found(forge)


def test_the_audit_lists_a_claim_with_no_record(forge: MemoryForge) -> None:
    forge.add(1, PARALLEL, *LABELS, ledger.CLAIMED)
    assert (audit.Anomaly.CLAIM_WITHOUT_RECORD, '#1') in _found(forge)


def test_the_audit_lists_the_closed_issues_that_carry_the_claim_label(forge: MemoryForge) -> None:
    """Closed by hand, or by a merge made outside `dispatch merge`, under a live dispatch or none."""
    for number in (1, 2, 3):
        forge.add(number, PARALLEL, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py'), 1, serialized.read())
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
        forge.add(number, PARALLEL, *LABELS)
        built = _dispatch(number, f'tests/test_{number}.py', workspace=f'b-{number}', branch=f'the-{number}')
        _ = claim.claim(forge, built, number, serialized.read())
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


def test_the_audit_passes_an_alert_with_no_kind_label(forge: MemoryForge) -> None:
    forge.add(1, None, ledger.ALERT)
    assert not {about for _, about in _found(forge)} & {'#1'}


def test_the_audit_lists_a_workspace_no_live_record_names(forge: MemoryForge) -> None:
    forge.add(1, PARALLEL, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py', workspace='b-one'), 1, serialized.read())
    found = _found(forge, ['default', 'b-one', 'b-gone'])
    assert {about for anomaly, about in found if anomaly is audit.Anomaly.WORKSPACE_WITHOUT_RECORD} == {
        'workspace b-gone'
    }


def test_the_audit_lists_a_directory_no_live_dispatch_names(forge: MemoryForge, tmp_path: Path) -> None:
    """A finished dispatch's directory is named, a clone of another repository in it too; a live one's is not.

    The live dispatches are a build and the review of its pull request, which
    stays live until the merge ends it, its workspace long removed.
    """
    forge.add(1, PARALLEL, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py', workspace='b-live'), 1, serialized.read())
    _ = claim.claim(forge, _dispatch(1, role='review', workspace='r-live', pr=7), 1, serialized.read())
    built = Products(tmp_path)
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
        forge.add(30, PARALLEL, *LABELS, ledger.CLAIMED, open_=anomaly is not audit.Anomaly.CLOSED_CLAIM)
    (tmp_path / 'b-30').mkdir()

    found = _found(forge, built=Products(tmp_path))

    assert (anomaly, '#30') in found
    assert not [about for listed, about in found if listed is audit.Anomaly.DIRECTORY_WITHOUT_RECORD]


# -- the milestone gate --------------------------------------------------------


def _not_formally_closed(forge: MemoryForge, how: str) -> None:
    """M1 in one of the states short of formally closed, M2 formally closed."""
    _phase(forge, M2, 200, closed=True)
    _phase(forge, M1, 100, closed=True)
    checkpoint = forge.issues_[101]
    if how == 'open':
        forge.milestones_[M1] = dataclasses.replace(forge.milestones_[M1], open=True)
    elif how == 'no checkpoint':
        checkpoint.labels.discard(milestones.CHECKPOINT)
    elif how == 'checkpoint open':
        checkpoint.open = True
    elif how == 'no acceptance':
        checkpoint.labels.discard(milestones.APPROVED)


SHORT_OF_CLOSED = ['open', 'no checkpoint', 'checkpoint open', 'no acceptance']


@pytest.mark.parametrize('how', SHORT_OF_CLOSED)
def test_a_claim_refuses_while_an_earlier_milestone_is_not_formally_closed(forge: MemoryForge, how: str) -> None:
    """An M3 issue (#903) claimed while M1 is open (#912's ruling, D§5)."""
    _not_formally_closed(forge, how)
    forge.add(903, M3, *LABELS)
    assert Precondition.MILESTONE in _refused(forge, _dispatch(903, 'tests/test_three.py'), 903)


@pytest.mark.parametrize('how', SHORT_OF_CLOSED)
def test_a_parallel_claim_passes_while_an_earlier_milestone_is_not_formally_closed(
    forge: MemoryForge, how: str
) -> None:
    """A `Parallel` issue (#911) in the same state (D§5)."""
    _not_formally_closed(forge, how)
    forge.add(911, PARALLEL, *LABELS)
    assert _claimed(forge, _dispatch(911, 'tests/test_eleven.py'), 911).live.session == SESSION


def test_a_claim_passes_once_every_earlier_milestone_is_formally_closed(forge: MemoryForge) -> None:
    _phase(forge, M1, 100, closed=True)
    _phase(forge, M2, 200, closed=True)
    forge.add(903, M3, *LABELS)
    assert _claimed(forge, _dispatch(903, 'tests/test_three.py'), 903).live.session == SESSION


def test_the_operators_word_passes_the_milestone_gate_and_is_recorded(forge: MemoryForge) -> None:
    forge.add(903, M3, *LABELS)
    word = 'Go ahead with #903 while M1 closes.'
    live = _claimed(forge, _dispatch(903, 'tests/test_three.py', word=word), 903).live
    assert live.waiver is not None
    assert live.waiver.quote == word
    assert {passed.split(':')[0] for passed in live.waiver.passed} == {M1, M2}
    assert (audit.Anomaly.OPERATOR_WORD, '#903') in _found(forge)


# -- the design-issue gate -----------------------------------------------------


def test_a_builder_claim_refuses_while_its_milestones_design_issue_is_open(forge: MemoryForge) -> None:
    """An M4 builder claim while the M4 design issue (#121) is open (D§5)."""
    for title, design in ((M1, 100), (M2, 200), (M3, 300)):
        _phase(forge, title, design, closed=True)
    forge.issues_[400].open = True
    forge.add(4001, M4, *LABELS)
    assert _refused(forge, _dispatch(4001, 'tests/test_four.py'), 4001) == {Precondition.DESIGN}


def test_a_builder_claim_refuses_where_the_milestone_names_no_design_issue(forge: MemoryForge) -> None:
    forge.milestones_[M1] = Milestone(M1, open=True, description='Its scope, and no design line.')
    forge.add(1001, M1, *LABELS)
    assert _refused(forge, _dispatch(1001, 'tests/test_one.py'), 1001) == {Precondition.DESIGN}


def test_a_design_claim_passes_on_the_open_design_issue_itself(forge: MemoryForge) -> None:
    for title, design in ((M1, 100), (M2, 200), (M3, 300)):
        _phase(forge, title, design, closed=True)
    forge.issues_[400].open = True
    live = _claimed(forge, _dispatch(400, 'docs/rfc/rfc-099-retirement.md', role='design'), 400).live
    assert live.front is not None and live.front.role is brief.Role.DESIGN


def test_an_approved_open_design_issue_passes_the_design_gate(forge: MemoryForge) -> None:
    forge.issues_[100].open = True
    forge.issues_[100].labels.add(milestones.APPROVED)
    forge.add(1001, M1, *LABELS)
    assert _claimed(forge, _dispatch(1001, 'tests/test_one.py'), 1001).live.session == SESSION


# -- path overlap --------------------------------------------------------------


def test_a_claim_overlapping_a_live_record_passes_and_records_the_overlap(forge: MemoryForge) -> None:
    """Slices 17 and 23b both owning the placement census (#911): settled at merge (§2 rule 2)."""
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'src/kluster/components/apps/hath/', 'tests/test_apps_placement.py'), 17)
    second = _claimed(forge, _dispatch(23, 'tests/test_apps_placement.py', session=OTHER_SESSION), 23).live
    assert len(second.overlaps) == 1 and '#17' in second.overlaps[0]


def test_two_claims_with_disjoint_paths_both_pass(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'src/kluster/components/apps/hath/', 'docs/operations.md#§3.5'), 17)
    second = _dispatch(23, 'src/kluster/components/apps/qbittorrent/', 'docs/operations.md#§3.6', session=OTHER_SESSION)
    assert _claimed(forge, second, 23).live.overlaps == ()


def test_a_claim_records_a_path_an_open_pull_request_changes(forge: MemoryForge) -> None:
    forge.add(23, PARALLEL, *LABELS)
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
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.5'), 17)
    forge.pulls_.append(
        Pull(
            number=924,
            body='Closes Aetf/kluster-ops#17',
            files=frozenset({'docs/operations.md', 'tests/test_new.py'}),
            by_bot=False,
        )
    )
    # `tests/test_new.py` is a file its dispatch does not own, so nothing but the file bounds the change to it.
    overlaps = _claimed(forge, _dispatch(23, owned, 'tests/'), 23).live.overlaps
    assert [overlap for overlap in overlaps if '#924' in overlap] == ['tests/ owns tests/test_new.py, open in #924']
    assert any('#17' in overlap for overlap in overlaps) == noted


def test_an_open_pull_request_is_bounded_by_the_dispatches_of_its_own_issue_alone(forge: MemoryForge) -> None:
    """The pull request's issue has no dispatch, and the section another issue's dispatch owns says nothing of it."""
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'docs/operations.md#§3.5'), 17)
    forge.pulls_.append(
        Pull(number=924, body='Closes Aetf/kluster-ops#24', files=frozenset({'docs/operations.md'}), by_bot=False)
    )
    overlaps = _claimed(forge, _dispatch(23, 'docs/operations.md#§3.6'), 23).live.overlaps
    assert len(overlaps) == 1 and '#924' in overlaps[0]


def test_a_bots_pull_request_holds_no_paths(forge: MemoryForge) -> None:
    forge.add(23, PARALLEL, *LABELS)
    forge.pulls_.append(Pull(number=778, body='Update a pin.', files=frozenset({'pyproject.toml'}), by_bot=True))
    assert _claimed(forge, _dispatch(23, 'pyproject.toml'), 23).live.overlaps == ()


def test_a_claim_ends_with_abandon_and_frees_its_paths(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_apps_placement.py'), 17)
    claim.abandon(forge, 17, SESSION, None)
    assert ledger.CLAIMED not in forge.issues_[17].labels
    assert _claimed(forge, _dispatch(23, 'tests/test_apps_placement.py', session=OTHER_SESSION), 23).live.overlaps == ()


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
    ('owned', 'says'),
    [
        ('docs/operations.md#§3.99', 'the file whole'),
        ('docs/a-document-to-come.md#§1', 'the file whole'),
        ('docs/operations.md#§12.4: the answer to a claim that fills', '`docs/operations.md#§12.4`'),
        ('docs/operations.md#§12.4 A claim that is filling up', '`docs/operations.md#§12.4`'),
        ('docs/operations.md#§12.4.1', 'the section that holds them'),
        ('docs/operations.md#§12.4.1: read it', 'the section that holds them'),
    ],
)
def test_a_claim_refuses_a_section_its_file_does_not_hold_once_and_says_what_to_own(
    forge: MemoryForge, owned: str, says: str
) -> None:
    forge.add(17, PARALLEL, *LABELS)
    dispatch = _dispatch(17, 'docs/operations.md#§3.5', owned)
    verdict = claim.check(forge, dispatch, 17, serialized.read(), CHECKOUT.get)
    assert [r.precondition for r in verdict.refusals] == [Precondition.SECTION]
    assert verdict.refusals[0].detail.startswith(f'{owned}: ') and says in verdict.refusals[0].detail


def test_a_record_naming_a_section_no_claim_would_take_still_reads(forge: MemoryForge) -> None:
    """Its section meets every other of the file whose place its words do not settle."""
    owned = ['docs/operations.md#§12.4: the answer to a claim that fills']
    _plant(forge, 30, _block({'event': 'claim', 'session': SESSION, 'front': {**RECORDED, 'owned': owned}}))
    forge.add(23, PARALLEL, *LABELS)
    overlaps = _claimed(forge, _dispatch(23, 'docs/operations.md#§12.4'), 23).live.overlaps
    assert len(overlaps) == 1 and '#30' in overlaps[0]


# -- the serialized files ------------------------------------------------------


def test_a_claim_refuses_a_serialized_file_an_open_pull_request_touches(forge: MemoryForge) -> None:
    """A claim owning AGENTS.md while an open pull request touches it (D§5)."""
    forge.add(23, PARALLEL, *LABELS)
    forge.pulls_.append(
        Pull(number=931, body='Closes Aetf/kluster-ops#930', files=frozenset({'AGENTS.md'}), by_bot=False)
    )
    assert Precondition.SERIALIZED in _refused(forge, _dispatch(23, 'AGENTS.md'), 23)


def test_a_claim_owning_a_serialized_file_passes_once_the_pull_request_touching_it_merged(forge: MemoryForge) -> None:
    forge.add(23, PARALLEL, *LABELS)
    assert _claimed(forge, _dispatch(23, 'AGENTS.md'), 23).live.session == SESSION


def test_a_serialized_file_serializes_claims_on_different_sections_of_it(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'AGENTS.md#The gate'), 17)
    refused = _refused(forge, _dispatch(23, 'AGENTS.md#Writing the code', session=OTHER_SESSION), 23)
    assert refused == {Precondition.SERIALIZED}


def test_the_serialized_set_refuses_a_text_that_names_none() -> None:
    with pytest.raises(serialized.SetUnreadable):
        _ = serialized.parse('* Shared files are listed nowhere.\n')


# -- the claim itself ----------------------------------------------------------


def test_a_claim_refuses_an_issue_another_dispatcher_holds(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    assert _refused(forge, _dispatch(17, 'tests/test_two.py', session=OTHER_SESSION), 17) == {Precondition.CLAIMED}


def test_a_claim_refuses_a_claim_label_with_no_record(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS, ledger.CLAIMED)
    assert _refused(forge, _dispatch(17, 'tests/test_one.py'), 17) == {Precondition.CLAIMED}


@pytest.mark.parametrize(
    ('labels', 'milestone', 'refusal'),
    [((), PARALLEL, Precondition.UNLABELED), (LABELS, None, Precondition.UNLABELED)],
)
def test_a_claim_refuses_an_issue_lacking_its_labels_or_milestone(
    forge: MemoryForge, labels: tuple[str, ...], milestone: str | None, refusal: Precondition
) -> None:
    forge.add(17, milestone, *labels)
    assert _refused(forge, _dispatch(17, 'tests/test_one.py'), 17) == {refusal}


def test_a_claim_refuses_a_brief_that_names_another_issue(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    assert _refused(forge, _dispatch(18, 'tests/test_one.py'), 17) == {Precondition.BRIEF_ISSUE}


def test_a_claim_refuses_an_rfc_slice_whose_issue_title_does_not_lead_with_it(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS, title='hath: the component')
    assert _refused(forge, _dispatch(17, 'tests/test_one.py', rfc='rfc-008 slice 17'), 17) == {Precondition.RFC_TITLE}


def test_an_rfc_slice_whose_issue_title_leads_with_it_passes(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS, title='rfc-008 slice 17: hath')
    assert _claimed(forge, _dispatch(17, 'tests/test_one.py', rfc='rfc-008 slice 17'), 17)


def test_a_review_is_recorded_under_the_build_claim_this_session_holds(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    review = _claimed(forge, _dispatch(17, role='review', pr=924), 17)
    assert review.front.role is brief.Role.REVIEW
    assert [path for d in ledger.claims(forge).live[17] for path in d.owned] == [OwnedPath.parse('tests/test_one.py')]


def test_a_review_refuses_an_issue_no_claim_of_this_session_holds(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    assert _refused(forge, _dispatch(17, role='review', pr=924), 17) == {Precondition.NOT_HELD}


def test_abandoning_another_sessions_claim_takes_the_operators_word(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    with pytest.raises(claim.Refused):
        claim.abandon(forge, 17, OTHER_SESSION, None)
    claim.abandon(forge, 17, OTHER_SESSION, 'That session died; end its claim.')
    assert ledger.claims(forge).live == {}


def test_a_claim_label_with_no_record_is_ended_on_the_operators_word_and_claimed_afresh(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS, ledger.CLAIMED)
    with pytest.raises(claim.Refused):
        claim.abandon(forge, 17, SESSION, None)
    claim.abandon(forge, 17, SESSION, 'Its dispatcher wrote no record; end it.')
    assert _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17).live.session == SESSION
    assert ledger.CLAIMED in forge.issues_[17].labels


# -- a session that builds -----------------------------------------------------


def _says(forge: MemoryForge, dispatch: claim.Dispatch, number: int) -> str:
    """What the one refusal of the claim says."""
    with pytest.raises(claim.Refused) as refused:
        _ = claim.claim(forge, dispatch, number, serialized.read(), text_of=CHECKOUT.get)
    (refusal,) = refused.value.refusals
    return refusal.detail


@pytest.mark.parametrize('role', ['builder', 'design'])
def test_a_session_that_builds_is_refused_a_second_issue(forge: MemoryForge, role: str) -> None:
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', session_builds='true'), 17)
    second = _dispatch(23, 'tests/test_two.py', role=role)
    assert _refused(forge, second, 23) == {Precondition.SESSION_BUILDS}
    assert '#17' in _says(forge, second, 23)
    assert _claimed(forge, dataclasses.replace(second, session=OTHER_SESSION), 23)
    _ = claim.abandon(forge, 17, SESSION, None)
    _ = claim.abandon(forge, 23, OTHER_SESSION, None)
    assert _claimed(forge, second, 23)


def test_a_session_that_holds_an_issue_builds_no_other_itself(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    itself = _dispatch(23, 'tests/test_two.py', session_builds='true')
    assert _refused(forge, itself, 23) == {Precondition.SESSION_BUILDS}
    assert '#17' in _says(forge, itself, 23)
    assert _claimed(forge, _dispatch(23, 'tests/test_two.py'), 23)


def test_a_session_that_builds_claims_its_own_issue_again_and_the_review_of_it(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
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
    """Comments on the other fields, as §1.1's example writes them, are no part of what is refused."""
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
    forge.milestones_[PARALLEL] = Milestone(PARALLEL, open=True, description='Beside the mainline.')
    forge.add(17, PARALLEL, *LABELS)
    with pytest.raises(ForgeError):
        _ = claim.claim(forge, _dispatch(17, 'tests/test_one.py'), 17, serialized.read())
    assert _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17).live.session == SESSION


def test_a_claim_after_its_label_came_off_by_hand_starts_a_new_run(forge: MemoryForge) -> None:
    """A merge takes `in-flight` off by hand, with no `end` record (dispatch.md §4)."""
    forge.add(17, PARALLEL, *LABELS)
    forge.add(23, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_old.py'), 17)
    forge.issues_[17].labels.discard(ledger.CLAIMED)
    again = _claimed(forge, _dispatch(17, 'tests/test_new.py', session=OTHER_SESSION), 17)
    assert again.owned == (OwnedPath.parse('tests/test_new.py'),)
    assert _claimed(forge, _dispatch(23, 'tests/test_old.py'), 23).live.overlaps == ()


def test_a_brief_claimed_again_after_an_edit_amends_its_dispatch(forge: MemoryForge) -> None:
    """The same workspace and branch are the same dispatch, whatever else the brief now says."""
    forge.add(17, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', workspace='b-one', branch='b-one-work'), 17)
    edited = _dispatch(17, 'tests/test_one.py', 'tests/test_two.py', workspace='b-one', branch='b-one-work')
    _ = claim.claim(forge, edited, 17, serialized.read())
    (live,) = ledger.claims(forge).live[17]
    assert (len(live.records), live.live.brief) == (2, edited.brief.sha256)


def test_a_brief_naming_neither_a_workspace_nor_a_branch_is_refused(forge: MemoryForge) -> None:
    """Its dispatch would have no name to be amended or ended by alone."""
    forge.add(17, PARALLEL, *LABELS)
    assert _refused(forge, _dispatch(17, 'tests/test_one.py', workspace='null'), 17) == {Precondition.UNNAMED}


def test_abandoning_a_named_dispatch_ends_it_alone(forge: MemoryForge) -> None:
    """A dispatch with no pull request of its own, a design or a builder that died, ends beside the issue's others."""
    forge.add(17, PARALLEL, *LABELS)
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
    forge.add(17, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py', workspace='b-one', branch='b-one-work'), 17)
    _ = _claimed(forge, _dispatch(17, 'tests/test_two.py', workspace='b-two', branch='b-two-work'), 17)
    forge.issues_[17].comments.append(Comment(_block({'version': 1, 'event': 'end', 'session': SESSION}), mine=True))
    assert ledger.claims(forge).live[17] == ()


def test_a_record_another_account_wrote_is_not_read(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    foreign = record.Record(event=record.Event.END, session=OTHER_SESSION).render()
    forge.issues_[17].comments.append(Comment(foreign, mine=False))
    (live,) = ledger.claims(forge).live[17]
    assert live.owned == (OwnedPath.parse('tests/test_one.py'),)


def _plant(forge: MemoryForge, number: int, body: str) -> None:
    forge.add(number, PARALLEL, *LABELS, ledger.CLAIMED)
    forge.issues_[number].comments.append(Comment(body, mine=True))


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
    forge.add(23, PARALLEL, *LABELS)
    assert _claimed(forge, _dispatch(23, 'tests/test_x.py'), 23).live.session == SESSION
    assert _refused(forge, _dispatch(30, 'tests/test_y.py'), 30) == {Precondition.RECORD_UNREADABLE}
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


# -- milestone titles ----------------------------------------------------------


@pytest.mark.parametrize('title', ['M5a — later', 'm3 — lowercase', 'Phase 5'])
def test_a_claim_on_a_milestone_neither_a_phase_nor_parallel_refuses(forge: MemoryForge, title: str) -> None:
    forge.milestones_[title] = Milestone(title, open=True, description='')
    forge.add(50, title, *LABELS)
    assert _refused(forge, _dispatch(50, 'tests/test_y.py'), 50) == {Precondition.MILESTONE}


def test_a_phase_claim_refuses_while_another_milestone_cannot_be_ordered(forge: MemoryForge) -> None:
    forge.milestones_['M5a — later'] = Milestone('M5a — later', open=True, description='')
    forge.add(1001, M1, *LABELS)
    assert _refused(forge, _dispatch(1001, 'tests/test_one.py'), 1001) == {Precondition.MILESTONE}


# -- the rest of the audit -----------------------------------------------------


def test_the_audit_lists_an_issue_in_two_decision_states(forge: MemoryForge) -> None:
    forge.add(1, PARALLEL, *LABELS, 'decision/pending', 'decision/lgtm')
    assert (audit.Anomaly.TWO_DECISIONS, '#1') in _found(forge)


def test_the_audit_lists_a_claimed_build_with_no_open_pull_request(forge: MemoryForge) -> None:
    forge.add(1, PARALLEL, *LABELS)
    forge.add(2, PARALLEL, *LABELS)
    _ = claim.claim(forge, _dispatch(1, 'tests/test_one.py'), 1, serialized.read())
    _ = claim.claim(forge, _dispatch(2, 'tests/test_two.py'), 2, serialized.read())
    forge.pulls_.append(Pull(number=9, body='Closes Aetf/kluster-ops#2', files=frozenset(), by_bot=False))
    found = {about for anomaly, about in _found(forge) if anomaly is audit.Anomaly.CLAIM_WITHOUT_PULL}
    assert found == {'#1'}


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
def test_a_serialized_claim_refuses_while_a_claimed_issues_paths_cannot_be_read(
    forge: MemoryForge, body: str | None
) -> None:
    """P3b and P3c of the second review: the unread claim may hold the serialized file."""
    if body is None:
        forge.add(30, PARALLEL, *LABELS, ledger.CLAIMED)
    else:
        _plant(forge, 30, body)
    forge.add(23, PARALLEL, *LABELS)
    with pytest.raises(claim.Refused) as refused:
        _ = claim.claim(forge, _dispatch(23, 'AGENTS.md'), 23, serialized.read())
    assert [r.precondition for r in refused.value.refusals] == [Precondition.SERIALIZED]
    assert '#30' in refused.value.refusals[0].detail
    assert _claimed(forge, _dispatch(23, 'tests/test_x.py'), 23).live.overlaps


def test_parallel_work_passes_while_a_milestone_cannot_be_ordered(forge: MemoryForge) -> None:
    forge.milestones_['M5a — later'] = Milestone('M5a — later', open=True, description='')
    forge.add(911, PARALLEL, *LABELS)
    assert _claimed(forge, _dispatch(911, 'tests/test_eleven.py'), 911).live.session == SESSION


@pytest.mark.parametrize('body', UNREADABLE.values(), ids=UNREADABLE.keys())
def test_an_unreadable_records_refusal_names_its_issue(forge: MemoryForge, body: str) -> None:
    _plant(forge, 30, body)
    with pytest.raises(claim.Refused) as refused:
        _ = claim.claim(forge, _dispatch(30, 'tests/test_y.py'), 30, serialized.read())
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
        waiver=record.Waiver(quote=QUOTE, passed=('M1 — bring-up: the milestone is open',)),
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
    forge.add(17, PARALLEL, *LABELS, ledger.CLAIMED)
    with pytest.raises(claim.WordRefused):
        _ = _dispatch(903, 'tests/test_three.py', word=word)
    with pytest.raises(claim.WordRefused):
        claim.abandon(forge, 17, SESSION, word)
    assert ledger.CLAIMED in forge.issues_[17].labels and not forge.issues_[17].comments


def test_a_record_a_cloud_sessions_proxy_ended_with_its_attribution_reads(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    (written,) = forge.issues_[17].comments
    forge.issues_[17].comments[0] = Comment(f'{written.body}\n\n{record.ATTRIBUTION}', mine=True)
    (live,) = ledger.claims(forge).live[17]
    assert live.owned == (OwnedPath.parse('tests/test_one.py'),)


def test_a_record_saved_with_crlf_line_endings_reads(forge: MemoryForge) -> None:
    forge.add(17, PARALLEL, *LABELS)
    _ = _claimed(forge, _dispatch(17, 'tests/test_one.py'), 17)
    (written,) = forge.issues_[17].comments
    forge.issues_[17].comments[0] = Comment(written.body.replace('\n', '\r\n'), mine=True)
    (live,) = ledger.claims(forge).live[17]
    assert live.owned == (OwnedPath.parse('tests/test_one.py'),)
