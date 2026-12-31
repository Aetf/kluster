"""`dispatch status`: what it says of a session's dispatch in each state, and of what nobody does.

Each state is made on `memory_forge`'s forge by the commands that make it, a
claim, a hold or an abandonment, or written there as the forge would hold it.
What is asserted of a line is the command or the person it names, since that is
what a session acts on, and every command that a line names is one the command
line takes. A forge that is written to while `status` reads it fails the case.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess as sp
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from memory_forge import MemoryForge, repositories
from memory_forge import run as run_cmd

from kluster.lib import workstation
from kluster.scripts.dispatch import brief, channel, claim, cli, forge, holds, ledger, ready, signs
from kluster.scripts.dispatch.forge import CODE, LEDGER, MAIN, QUEUE, Bucket, Deploy, Gh, PullRequest, Update
from kluster.scripts.dispatch.products import Products
from kluster.scripts.dispatch.status import UNTENDED, Status, contains, status

MINE, THEIRS = 'session-a', 'session-b'
LABELS = ('area/ops', 'kind/task')
ISSUE, OTHER, PULL, OTHER_PULL = 900, 901, 4900, 4901
BRANCH, OTHER_BRANCH = 'b-900-work', 'b-901-work'
#: A machine that keeps no dispatch's directory.
NOWHERE = Products(Path('/nonexistent'))
HEAD, FIXED = 'a' * 40, 'b' * 40


def _claim(on: MemoryForge, issue: int, session: str, role: str, **front: object) -> None:
    fields: dict[str, object] = {'issue': issue, 'role': role, 'done': 'It lands.', 'owned': [], **front}
    text = ''.join(f'{name}: {json.dumps(value)}\n' for name, value in fields.items())
    dispatched = claim.Dispatch(brief.read(f'---\n{text}---\n'.encode()), session)
    _ = claim.claim(on, dispatched, issue, now=on.clock.now)


def _claim_build(on: MemoryForge, issue: int, session: str, branch: str, **front: object) -> None:
    _claim(
        on,
        issue,
        session,
        'builder',
        **{'owned': ['src/x.py'], 'closes': True, 'workspace': f'b-{issue}', 'branch': branch} | front,
    )


def _build(on: MemoryForge, issue: int, session: str, branch: str, **front: object) -> None:
    on.add(issue, *LABELS)
    _claim_build(on, issue, session, branch, **front)


def _open(on: MemoryForge, issue: int = ISSUE, number: int = PULL, branch: str = BRANCH) -> None:
    body = f'Refs {LEDGER}#{issue}'
    on.requests[number] = PullRequest(number, 'the work', body, 'OPEN', branch, HEAD, '', ())


def _review(on: MemoryForge) -> None:
    _claim(on, ISSUE, MINE, 'review', workspace='r-900', pr=PULL)


def _reviewed(on: MemoryForge) -> None:
    _open(on)
    _review(on)
    _ = on.tell(CODE, PULL, f'## Review\n\nHead {HEAD}.')


def _queue(on: MemoryForge, issue: int = ISSUE, number: int = PULL, session: str = MINE) -> None:
    on.comment(issue, ready.Ready(session, number, HEAD).render())
    on.label_pull(number, QUEUE)


def _becomes(on: MemoryForge, number: int = PULL, **change: object) -> None:
    on.requests[number] = PullRequest(**{**vars(on.requests[number]), **change})  # pyright: ignore[reportArgumentType] -- each case names a field with its type


@pytest.fixture
def on() -> MemoryForge:
    """A forge on which the session holds one build, which leaves its issue open."""
    made = MemoryForge()
    _build(made, ISSUE, MINE, BRANCH, closes=False)
    return made


def _status(
    on: MemoryForge,
    session: str | None = MINE,
    workspaces: Sequence[str] = (),
    built: Products = NOWHERE,
    contains_: Callable[[str], bool] | None = None,
    *,
    jj: bool = True,
) -> Status:
    def written(what: str) -> None:
        raise AssertionError(f'`status` wrote to the forge: {what}')

    on.after_write = written
    said = status(on, session, on.clock.now, lambda: workspaces, built, contains_, jj=jj)
    on.after_write = None
    return said


# -- what the session holds ---------------------------------------------------


def _pushed(on: MemoryForge) -> None:
    on.moves[BRANCH] = [Update('0' * 40, HEAD, on.clock.now, mine=True)]


def _dispatched(on: MemoryForge) -> None:
    _open(on)
    _review(on)


def _fixed(on: MemoryForge) -> None:
    _reviewed(on)
    _becomes(on, head=FIXED)


def _queued(on: MemoryForge) -> None:
    _reviewed(on)
    _queue(on)


def _blocked(on: MemoryForge) -> None:
    _queued(on)
    on.add(OTHER, *LABELS, title='a reading')
    on.link(OTHER, ISSUE)


def _left_out(on: MemoryForge) -> None:
    _queued(on)
    on.comment(ISSUE, ready.left_out(PULL, 'It conflicts.'))
    on.unlabel_pull(PULL, QUEUE)


def _landed(on: MemoryForge) -> None:
    _queued(on)
    _becomes(on, state='MERGED')


def _by_hand(on: MemoryForge) -> None:
    _reviewed(on)
    _becomes(on, state='MERGED')


def _closed(on: MemoryForge) -> None:
    _reviewed(on)
    _becomes(on, state='CLOSED')


def _elsewhere(on: MemoryForge) -> None:
    _open(on, OTHER)
    _becomes(on, state='MERGED')


def _again(on: MemoryForge) -> None:
    _open(on)
    _becomes(on, state='MERGED')
    _ = claim.abandon(on, ISSUE, MINE, None)
    _claim_build(on, ISSUE, MINE, BRANCH, closes=False)


def _closing(happens: Callable[[MemoryForge], object]) -> Callable[[MemoryForge], object]:
    """`happens` to a build that closes its issue, which is closed then."""

    def happened(on: MemoryForge) -> None:
        _claim_build(on, ISSUE, MINE, BRANCH)
        _ = happens(on)
        on.issues_[ISSUE].open = False

    return happened


def _built_by_the_session(on: MemoryForge) -> None:
    _claim_build(on, ISSUE, MINE, BRANCH, closes=False, session_builds=True)
    _reviewed(on)


def _opened_elsewhere(on: MemoryForge) -> None:
    _claim_build(on, ISSUE, MINE, BRANCH, closes=False, pr=PULL)


#: Each state of the build, by what makes it and what the line of it has to name.
STATES: dict[str, tuple[Callable[[MemoryForge], object], Sequence[str]]] = {
    'claimed': (lambda on: None, [f'{CODE} has no branch of that name', f'`dispatch push {BRANCH}`']),
    'claimed-on-the-branch-of-another-issues-landing': (_elsewhere, [f'`dispatch push {BRANCH}`']),
    'claimed-again-once-its-branch-had-landed': (_again, [f'`dispatch push {BRANCH}`']),
    'its-pull-request-in-another-repository': (_opened_elsewhere, [f'{CODE} has no branch of that name']),
    'pushed': (
        _pushed,
        ['2026-12-24 12:00', f'`dispatch pr open --head {BRANCH} --title <title> --body-file <file>`'],
    ),
    'open': (_open, [f'`dispatch gates {PULL}`', f'`dispatch claim {ISSUE} <brief>`']),
    'under-review': (_dispatched, ['its reviewer', HEAD[:12]]),
    'pushed-again-after-its-review': (_fixed, ['its reviewer', FIXED[:12]]),
    'reviewed': (_reviewed, [f'`dispatch merge {PULL} {HEAD} --queue --remains ']),
    'reviewed-and-built-by-the-session': (_built_by_the_session, ['its reviewer has closed the round']),
    'queued': (_queued, ['needs this session no more']),
    'queued-behind-another-issue': (_blocked, [f'#{OTHER} (a reading)']),
    'left-out': (
        _left_out,
        ['left out', 'have the new head reviewed', f'`dispatch merge {PULL} {HEAD} --queue --remains '],
    ),
    'landed': (_landed, ['`dispatch land`']),
    'merged-by-hand': (_by_hand, [f'`dispatch merge {PULL} {HEAD} --queue --remains ']),
    'landed-with-its-issue-closed': (_closing(_landed), ['`dispatch land`']),
    'merged-by-hand-with-its-issue-closed': (_closing(_by_hand), [f'`dispatch merge {PULL} {HEAD} --queue`']),
    'at-work-with-its-issue-closed': (_closing(_open), ['-f state=open`', f'`dispatch abandon {ISSUE} ']),
    'closed': (
        _closed,
        ['closed without a merge', f"`dispatch abandon {ISSUE} --dispatch 'workspace b-900 on branch {BRANCH}'`"],
    ),
    'at-the-operator': (lambda on: on.relabel(ISSUE, add=['decision/pending']), ['operator', '`decision/pending`']),
}


@pytest.mark.parametrize(('happens', 'names'), STATES.values(), ids=STATES)
def test_a_build_is_told_where_it_stands_and_what_is_next(
    on: MemoryForge, happens: Callable[[MemoryForge], object], names: Sequence[str]
) -> None:
    _ = happens(on)

    said = _status(on)

    assert said.held[0].startswith(f'#{ISSUE}, workspace b-900 on branch {BRANCH}: ')
    assert [name for name in names if name not in said.held[0]] == []
    assert not said.nobodys, 'what the session holds is said once'


def test_a_review_waits_for_its_reviewer_and_then_for_the_merge(on: MemoryForge) -> None:
    _dispatched(on)
    assert 'its reviewer' in _status(on).held[1]

    _ = on.tell(CODE, PULL, f'## Review\n\nHead {HEAD}.')
    assert 'ends with the merge' in _status(on).held[1]

    _queue(on)
    _becomes(on, head=FIXED)  # a lander's rebase
    assert 'ends with the merge' in _status(on).held[1]

    _becomes(on, state='MERGED')
    assert 'ends with the close-out' in _status(on).held[1]


@pytest.mark.parametrize('here', [False, True], ids=['no-such-number-here', 'another-work-of-that-number-here'])
def test_a_review_of_another_repositorys_pull_request_is_told_nothing_of_ours(on: MemoryForge, here: bool) -> None:
    if here:
        _open(on, OTHER, PULL, OTHER_BRANCH)
    _review(on)

    said = _status(on).held[1]

    assert f'#{PULL} is no pull request of {CODE} that names this issue' in said
    assert f"`dispatch abandon {ISSUE} --dispatch 'workspace r-900'`" in said


def _design_forge() -> MemoryForge:
    made = MemoryForge()
    made.add(ISSUE, *LABELS)
    _claim(made, ISSUE, MINE, 'design', workspace='d-900')
    return made


@pytest.mark.parametrize('first', ['', f'**{MINE}**\n\n'], ids=['by-an-agent', 'by-the-session-under-its-name'])
def test_an_issue_design_is_told_apart_once_its_design_comment_stands(first: str) -> None:
    on = _design_forge()

    working = _status(on).held[0]
    assert '2026-12-24 12:00 UTC' in working
    assert f"`dispatch abandon {ISSUE} --dispatch 'workspace d-900'`" in working

    on.clock.now += timedelta(minutes=15)
    on.comment(ISSUE, f'{first}# Design: split the queue\n\nProposal.')

    posted = _status(on).held[0]
    assert posted != working
    assert '2026-12-24 12:15 UTC' in posted
    assert '2026-12-24 12:00 UTC' not in posted
    assert f"`dispatch abandon {ISSUE} --dispatch 'workspace d-900'`" in posted


_NON_DESIGN_EVENTS: dict[str, Callable[[MemoryForge], object]] = {
    'operator-comment': lambda f: f.comment(ISSUE, 'Have you considered the edge case?'),
    'design-question': lambda f: f.comment(ISSUE, '## Design question\n\nWhy this order?'),
    'dispatch-say': lambda f: channel.say(f, MINE, f'{LEDGER}#{ISSUE}', 'The design is still at work.'),
    'another-sessions-design': lambda f: channel.say(f, THEIRS, f'{LEDGER}#{ISSUE}', '## Design: of our half'),
    'sibling-claim': lambda f: _claim_build(f, ISSUE, MINE, BRANCH),
    'strangers-design': lambda f: f.write(LEDGER, ISSUE, '# Design: forged\n\nDo X.', author='stranger'),
}


@pytest.mark.parametrize('happens', _NON_DESIGN_EVENTS.values(), ids=_NON_DESIGN_EVENTS)
def test_a_non_design_comment_leaves_an_issue_design_at_work(happens: Callable[[MemoryForge], object]) -> None:
    on = _design_forge()
    before = _status(on).held[0]
    on.clock.now += timedelta(minutes=15)
    _ = happens(on)

    [design_line] = [line for line in _status(on).held if 'workspace d-900' in line]
    assert design_line == before


def test_amending_an_issue_design_resets_it_to_at_work_until_a_later_design_comment() -> None:
    on = _design_forge()
    on.clock.now += timedelta(minutes=15)
    on.comment(ISSUE, '## Design: round 1\n\nFirst cut.')
    round1 = _status(on).held[0]
    assert '2026-12-24 12:15 UTC' in round1

    on.clock.now += timedelta(minutes=15)
    _claim(on, ISSUE, MINE, 'design', workspace='d-900', done='Round 2.')
    amended = _status(on).held[0]
    assert amended != round1
    assert '2026-12-24 12:30 UTC' in amended
    assert '2026-12-24 12:15 UTC' not in amended

    on.clock.now += timedelta(minutes=15)
    on.comment(ISSUE, '## Design (round 2)\n\nRevised.')
    round2 = _status(on).held[0]
    assert round2 != amended
    assert '2026-12-24 12:45 UTC' in round2
    assert '2026-12-24 12:30 UTC' not in round2


@pytest.mark.parametrize(
    ('wait', 'reply'),
    [
        (f'{ledger.DECISION}pending', f'{ledger.DECISION}lgtm'),
        (f'{ledger.DECISION}pending', f'{ledger.DECISION}responded'),
        (ledger.OPERATOR, None),
    ],
    ids=['decision-lgtm', 'decision-responded', 'operator-action'],
)
def test_operator_wait_outranks_a_posted_design_until_the_label_comes_off(wait: str, reply: str | None) -> None:
    on = _design_forge()
    on.clock.now += timedelta(minutes=15)
    on.comment(ISSUE, '# Design: proposal\n\nReady for a ruling.')
    on.relabel(ISSUE, add=[wait])

    waiting = _status(on).held[0]
    assert 'operator' in waiting and f'`{wait}`' in waiting
    assert f"`dispatch abandon {ISSUE} --dispatch 'workspace d-900'`" not in waiting

    on.relabel(ISSUE, remove=[wait], add=(reply,) if reply is not None else ())
    after = _status(on).held[0]
    assert '2026-12-24 12:15 UTC' in after
    assert f"`dispatch abandon {ISSUE} --dispatch 'workspace d-900'`" in after


@pytest.mark.parametrize('here', [False, True], ids=['no-such-number-here', 'another-work-of-that-number-here'])
def test_a_design_of_another_repositorys_pull_request_is_told_nothing_of_ours(here: bool) -> None:
    on = MemoryForge()
    on.add(ISSUE, *LABELS)
    if here:
        on.add(OTHER, *LABELS)
        _open(on, OTHER, PULL, OTHER_BRANCH)
    _claim(on, ISSUE, MINE, 'design', owned=['docs/x.md'], closes=False, workspace='d-900', pr=PULL)
    on.clock.now += timedelta(minutes=15)
    on.comment(ISSUE, '# Design: note\n\nPoints at a PR elsewhere.')

    said = _status(on).held[0]
    assert f'#{PULL} is no pull request of {CODE} that names this issue' in said
    assert f"`dispatch abandon {ISSUE} --dispatch 'workspace d-900'`" in said
    assert '2026-12-24 12:15 UTC' not in said


@pytest.mark.parametrize(
    ('state', 'names'),
    [('MERGED', f'`dispatch merge {PULL} {HEAD} --queue'), ('CLOSED', 'closed without a merge')],
    ids=['merged', 'closed'],
)
def test_a_design_on_a_pull_request_that_an_ended_design_opened_is_told_where_that_stands(
    state: str, names: str
) -> None:
    on = MemoryForge()
    on.add(ISSUE, *LABELS)
    _claim(on, ISSUE, MINE, 'design', owned=['docs/x.md'], closes=False, workspace='d-900', branch=BRANCH)
    _open(on)
    _ = claim.abandon(on, ISSUE, MINE, None)
    _claim(on, ISSUE, MINE, 'design', owned=['docs/x.md'], closes=False, workspace='d-901', pr=PULL)
    _becomes(on, state=state)

    [said] = _status(on).held

    assert names in said


def test_a_session_is_told_of_no_other_sessions_dispatch(on: MemoryForge) -> None:
    said = _status(on, THEIRS)

    assert str(said) == f'Session {THEIRS} holds nothing, and nothing waits for anybody.'


# -- what nobody does ---------------------------------------------------------


@pytest.fixture
def queued() -> MemoryForge:
    """A forge with a pull request of another session in the queue, which nothing holds."""
    made = MemoryForge()
    _build(made, OTHER, THEIRS, OTHER_BRANCH)
    _open(made, OTHER, OTHER_PULL, OTHER_BRANCH)
    _queue(made, OTHER, OTHER_PULL, THEIRS)
    return made


def _moved(on: MemoryForge) -> None:
    on.moves[MAIN] = [Update('0' * 40, HEAD, on.clock.now, mine=True)]


def test_a_queue_that_nobody_lands_is_told_and_one_that_somebody_does_is_not(queued: MemoryForge) -> None:
    _moved(queued)
    assert not _status(queued).nobodys

    queued.clock.now += UNTENDED
    [told] = _status(queued).nobodys
    assert f'#{OTHER_PULL} may land' in told
    assert '`dispatch land`' in told

    _moved(queued)
    assert not _status(queued).nobodys


def test_a_pull_request_that_something_holds_is_told_with_that_and_never_as_one_nobody_lands(
    queued: MemoryForge,
) -> None:
    queued.add(ISSUE, *LABELS, title='a window')
    queued.link(ISSUE, OTHER)
    queued.clock.now += UNTENDED

    [told] = _status(queued).nobodys

    assert f'#{OTHER_PULL}, queued 2026-12-24 12:00 UTC, waits for #{ISSUE} (a window)' in told


def test_a_pull_request_that_no_landing_moves_is_told_with_the_record_to_mend(queued: MemoryForge) -> None:
    queued.comment(OTHER, f'{ready.HEADING}\n\nWith no block.')
    queued.clock.now += UNTENDED

    [told] = _status(queued).nobodys

    assert f'#{OTHER_PULL}, queued ' in told
    assert 'no `json` block' in told


def test_two_that_are_built_on_one_another_wait_for_nothing_but_a_landing(queued: MemoryForge) -> None:
    _build(queued, ISSUE, THEIRS, BRANCH)
    _open(queued)
    queued.comment(ISSUE, ready.Ready(THEIRS, PULL, HEAD, start=HEAD, on=OTHER_PULL).render())
    queued.label_pull(PULL, QUEUE)
    queued.clock.now += UNTENDED

    [told] = _status(queued).nobodys

    assert f'#{OTHER_PULL}, #{PULL} may land' in told


def test_a_close_out_that_is_owed_is_told(queued: MemoryForge) -> None:
    _becomes(queued, OTHER_PULL, state='MERGED')

    [told] = _status(queued).nobodys

    assert f'#{OTHER_PULL}' in told
    assert '`dispatch land`' in told


def test_what_holds_main_is_told_with_its_reason_its_age_and_what_ends_it() -> None:
    on = MemoryForge()
    on.add(ISSUE, *LABELS)
    holds.hold(on, ISSUE, 'the disks are read\n\nuntil noon', MINE)

    [told] = _status(on, THEIRS).nobodys

    assert f'since 2026-12-24 12:00 UTC, by dispatcher session {MINE}: the disks are read until noon. ' in told
    assert f'`dispatch hold {ISSUE} --lift`' in told


def _deploy(on: MemoryForge, bucket: Bucket, *, approval: bool = False) -> Deploy:
    return Deploy(len(on.deploys) + 1, HEAD, bucket, on.clock.now, approval)


def test_a_failed_deploy_is_told_until_somebody_repairs_it_or_a_later_one_succeeds() -> None:
    on = MemoryForge()
    alert = on.raise_alert()
    on.deploys = [_deploy(on, Bucket.FAIL)]
    [told] = _status(on).nobodys
    assert f'`dispatch claim {alert} <brief>`' in told

    _claim(on, alert, THEIRS, 'builder', owned=['src/x.py'], closes=False, workspace='b-repair')
    assert not _status(on).nobodys

    _ = claim.abandon(on, alert, THEIRS, None)
    on.deploys = [_deploy(on, Bucket.PASS), *on.deploys]
    assert not _status(on).nobodys


def test_a_deploy_at_the_approval_is_told_as_the_operators() -> None:
    on = MemoryForge()
    waiting = _deploy(on, Bucket.PENDING, approval=True)
    on.deploys = [waiting]

    [told] = _status(on).nobodys

    assert waiting.url in told
    assert "the operator's" in told


def test_a_claim_is_told_as_one_to_take_exactly_when_another_session_may_end_it(on: MemoryForge) -> None:
    on.clock.now += signs.QUIET - timedelta(minutes=1)
    assert not _status(on, THEIRS).nobodys

    on.clock.now += timedelta(minutes=1)
    [told] = _status(on, THEIRS).nobodys
    assert f'`dispatch abandon {ISSUE}`' in told
    assert not _status(on, MINE).nobodys

    # Its holder is alive on another issue.
    on.add(OTHER, *LABELS)
    _ = on.tell(LEDGER, OTHER, f'**{MINE}**\n\nStill here.')
    assert not _status(on, THEIRS).nobodys
    on.clock.now += signs.QUIET
    _ = claim.abandon(on, ISSUE, THEIRS, None, now=on.clock.now)
    assert not _status(on, THEIRS).nobodys


def test_a_claim_that_nothing_says_the_holder_of_is_told(on: MemoryForge) -> None:
    on.issues_[ISSUE].comments.clear()
    on.posts.clear()

    [told] = _status(on).nobodys

    assert f'`dispatch abandon {ISSUE}`' in told


def test_what_no_live_dispatch_has_here_is_told_unless_what_is_live_is_unknown(on: MemoryForge, tmp_path: Path) -> None:
    built = Products(tmp_path)
    for name in ('b-900', 'b-gone'):
        built.of(name).mkdir()
    here = ['default', 'b-900', 'r-gone']

    [told] = _status(on, THEIRS, here, built).nobodys
    assert told.startswith(f'the workspace r-gone, {tmp_path / "b-gone"}: on this machine')

    on.add(OTHER, *LABELS, 'in-flight')
    assert not [told for told in _status(on, THEIRS, here, built).nobodys if 'r-gone' in told]


def test_a_checkout_that_is_no_jj_repository_is_still_told_what_the_session_holds(on: MemoryForge) -> None:
    def workspaces() -> list[str]:
        raise forge.ForgeError('`jj workspace list` failed: There is no jj repo in "."')

    assert status(on, MINE, on.clock.now, workspaces, NOWHERE) == _status(on)


# -- stale checkout -----------------------------------------------------------


def test_a_checkout_behind_main_warns_on_its_first_line(on: MemoryForge) -> None:
    on.main_head = HEAD

    held = _status(on, MINE, contains_=lambda _: False, jj=True)
    empty = _status(on, THEIRS, contains_=lambda _: False, jj=True)
    plain_git = _status(on, THEIRS, contains_=lambda _: False, jj=False)
    current = _status(on, MINE, contains_=lambda _: True, jj=True)

    assert held.stale is not None
    assert HEAD[:12] in held.stale
    assert '`jj git fetch && jj rebase -b @ -d main`' in held.stale
    assert str(held).splitlines()[0] == held.stale

    assert empty.stale == held.stale
    assert str(empty).splitlines() == [empty.stale, f'Session {THEIRS} holds nothing, and nothing waits for anybody.']

    assert plain_git.stale is not None
    assert HEAD[:12] in plain_git.stale
    assert '`jj ' not in plain_git.stale
    assert 'fetch' in plain_git.stale and '`main`' in plain_git.stale
    assert str(plain_git).splitlines()[0] == plain_git.stale

    assert current.stale is None


def test_an_unreadable_checkout_skips_the_stale_warning_without_failing(on: MemoryForge) -> None:
    on.main_head = HEAD

    def unreadable(_commit: str) -> bool:
        raise forge.ForgeError('`git rev-parse --verify HEAD` failed: not a git repository')

    assert _status(on, MINE, contains_=unreadable) == _status(on)


def test_contains_reports_ancestry_in_a_git_checkout_and_refuses_outside_a_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote, _ = repositories(tmp_path, monkeypatch)
    repo = remote.other
    base = remote.ref('main')

    assert contains(repo, base) is True

    _ = run_cmd(repo, 'git', 'checkout', '-q', '-b', 'sibling')
    _ = (repo / 'sibling.txt').write_text('sibling\n')
    _ = run_cmd(repo, 'git', 'add', '--', 'sibling.txt')
    _ = run_cmd(repo, 'git', 'commit', '-q', '-m', 'sibling')
    sibling = run_cmd(repo, 'git', 'rev-parse', 'HEAD').strip()

    _ = run_cmd(repo, 'git', 'checkout', '-q', 'main')
    _ = (repo / 'local.txt').write_text('local\n')
    _ = run_cmd(repo, 'git', 'add', '--', 'local.txt')
    _ = run_cmd(repo, 'git', 'commit', '-q', '-m', 'local')
    head = run_cmd(repo, 'git', 'rev-parse', 'HEAD').strip()

    assert contains(repo, head) is True
    assert contains(repo, base) is True
    assert contains(repo, sibling) is False
    assert contains(repo, '0' * 40) is False

    outside = tmp_path / 'outside'
    outside.mkdir()
    with pytest.raises(forge.ForgeError):
        _ = contains(outside, base)


def test_contains_reads_a_jj_checkout_without_snapshotting_the_working_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote, checkout = repositories(tmp_path, monkeypatch)
    base = remote.ref('main')
    ahead = remote.commit('main', 'remote.txt', 'ahead\n')

    assert contains(checkout, base) is True

    _ = (checkout / 'local.txt').write_text('local\n')
    _ = run_cmd(checkout, 'jj', 'commit', '-m', 'local')
    local_head = run_cmd(
        checkout, 'jj', '--ignore-working-copy', 'log', '-r', '@-', '--no-graph', '-T', 'commit_id'
    ).strip()

    _ = run_cmd(checkout, 'jj', 'new', base)
    _ = (checkout / 'side.txt').write_text('side\n')
    _ = run_cmd(checkout, 'jj', 'commit', '-m', 'side')
    sibling = run_cmd(
        checkout, 'jj', '--ignore-working-copy', 'log', '-r', '@-', '--no-graph', '-T', 'commit_id'
    ).strip()
    _ = run_cmd(checkout, 'jj', 'new', local_head)

    _ = (checkout / 'unsnapshotted.txt').write_text('dirty\n')
    assert (
        run_cmd(checkout, 'jj', '--ignore-working-copy', 'log', '-r', '@', '--no-graph', '-T', 'empty').strip()
        == 'true'
    )

    assert contains(checkout, local_head) is True
    assert contains(checkout, base) is True
    assert contains(checkout, sibling) is False
    assert contains(checkout, ahead) is False
    assert (
        run_cmd(checkout, 'jj', '--ignore-working-copy', 'log', '-r', '@', '--no-graph', '-T', 'empty').strip()
        == 'true'
    )


# -- the command --------------------------------------------------------------


def test_every_command_a_line_names_is_one_that_dispatch_takes() -> None:
    lines: list[str] = []
    for happens, _ in STATES.values():
        on = MemoryForge()
        _build(on, ISSUE, MINE, BRANCH, closes=False)
        _ = happens(on)
        on.clock.now += UNTENDED
        said = _status(on, THEIRS), _status(on, MINE)
        lines += [line for one in said for line in (*one.held, *one.nobodys)]
    for posted in (False, True):
        on = _design_forge()
        if posted:
            on.comment(ISSUE, '# Design: proposal')
        said = _status(on, THEIRS), _status(on, MINE)
        lines += [line for one in said for line in (*one.held, *one.nobodys)]
    pr_design = MemoryForge()
    pr_design.add(ISSUE, *LABELS)
    _claim(pr_design, ISSUE, MINE, 'design', owned=['docs/x.md'], closes=False, workspace='d-900', pr=PULL)
    lines += [*_status(pr_design, MINE).held]
    named = {command for line in lines for command in re.findall(r'`dispatch ([^`]+)`', line)}

    assert named
    for command in named:
        words = shlex.split(re.sub(r'<[^>]+>', 'x', command))
        _ = cli.build_parser().parse_args(cli.arguments(words))


def test_a_reading_command_asks_for_each_thing_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    asked: list[str] = []

    def run(command: Sequence[str], **_: object) -> sp.CompletedProcess[str]:
        asked.append(command[2])
        return sp.CompletedProcess(command, 0, 'HTTP/2.0 200 OK\n\n{"object": {"sha": "tip"}}', '')

    monkeypatch.setattr(forge.sp, 'run', run)
    gh = Gh(tmp_path / 'answers', once=True)

    assert (gh.main(), gh.main()) == ('tip', 'tip')
    assert len(asked) == 1


def test_dispatch_status_cli_warns_when_the_checkout_is_behind_main(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    remote, checkout = repositories(tmp_path, monkeypatch)
    tip = remote.commit('main', 'ahead.txt', 'ahead\n')
    on = MemoryForge(main_head=tip)
    monkeypatch.setenv(cli.SESSION, MINE)
    monkeypatch.setattr(cli, 'Gh', lambda *, once=False: on)
    monkeypatch.setattr(workstation, 'repo_root', lambda: checkout)
    monkeypatch.setattr(cli.products, 'Products', lambda: NOWHERE)

    assert cli.main(['status']) == cli.DONE

    first_line = capsys.readouterr().out.splitlines()[0]
    assert tip[:12] in first_line
    assert '`jj git fetch && jj rebase -b @ -d main`' in first_line
