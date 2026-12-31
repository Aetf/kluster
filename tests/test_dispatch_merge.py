"""`dispatch merge` of one pull request, run with the pinned `jj` against `memory_forge`'s git remote and forge.

Each case queues it and lands the queue. Every wait runs on a clock of the
case's own, which only a pause advances. The records are written by `dispatch
claim` into the same forge. What several do in one queue is
`test_dispatch_train`'s.
"""

from __future__ import annotations

import logging
import re
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from functools import partial
from pathlib import Path

import pinned_tools
import pytest
from memory_forge import BODY, RUN, TAKES, Remote, RemoteForge, alone, cloned, made_once, plain, run

from kluster.lib import workstation
from kluster.scripts.dispatch import (
    audit,
    brief,
    claim,
    cli,
    hooks,
    ledger,
    merge,
    prcheck,
    products,
    ready,
    record,
    signs,
    train,
)
from kluster.scripts.dispatch.forge import Comment, PullRequest

ISSUE = 917
PULL = 4917
WORKSPACE = 'b-917'
BRANCH = 'b-917-merge'
SESSION = 'session-of-the-dispatcher'
#: Another slice of the issue, dispatched beside the one that merges.
SIBLING = 'b-917-m2'
SIBLING_BRANCH = 'b-917-m2-work'
#: Another issue the description closes, beside the dispatch's own.
OTHER = 918
#: A stack preview that a case has fail.
RED_PREVIEW = 'preview (k8s-base)'


@pytest.fixture(scope='module', autouse=True)
def pinned_jj() -> None:
    """The pinned `jj`, refused when missing rather than skipped."""
    pinned_tools.require('jj')


class LeftOut(Exception):
    """The pull request was left out of the queue, for the reason given."""


@dataclass
class World:
    """The remote, the dispatcher's checkout, the forge, the head the review read, and the root of the builds."""

    remote: Remote
    checkout: Path
    forge: RemoteForge
    reviewed: str
    built: products.Products

    def review(self, head: str, heading: str = '## Review (combined)') -> None:
        held = self.forge.requests[PULL]
        comment = Comment(f'{heading}\n\nReviewed head: `{head}`.\n\n**Verdict: approve.**', mine=True)
        self.forge.requests[PULL] = replace(held, comments=(*held.comments, comment))

    def merge(
        self,
        remains: str | None = None,
        repository: merge.Jj | None = None,
        word: str | None = None,
        past: Sequence[str] = (),
        session: str = SESSION,
    ) -> PullRequest:
        """Queue the pull request and land the queue, as `dispatch merge <pr> <head> --land` does."""
        asked = merge.Asked.of(PULL, self.reviewed, remains=remains, operator_word=word, past=past)
        repository = repository or merge.Jj(self.checkout)
        merge.queue(self.forge, repository, asked, session)
        wait = self.forge.clock.wait()
        out = train.land(self.forge, repository, session, pull=PULL, wait=wait, built=self.built, rules={})
        if PULL in out:
            raise LeftOut(out[PULL])
        return self.forge.pull_request(PULL)

    def moves(self) -> int:
        """How many times a lander moved `main`."""
        return len(self.forge.moves.get('main', []))

    def head(self, revision: str = BRANCH) -> str:
        return run(self.checkout, 'jj', 'log', '-r', revision, '--no-graph', '-T', 'commit_id')

    def landed(self) -> None:
        """The work is on the forge's `main`, on top of the `main` that moved, and the dispatch has ended."""
        assert self.forge.requests[PULL].state == 'MERGED'
        main = self.remote.ref('main')
        assert run(self.remote.bare, 'git', 'show', f'{main}:work.txt') == 'the work\n'
        assert run(self.remote.bare, 'git', 'show', f'{main}:base.txt') == 'base.txt once main moved\n'
        assert not self.dispatches()
        assert not ledger.claimed(self.forge.issue(ISSUE))
        assert WORKSPACE not in _workspaces(self)
        assert not (self.checkout / '.claude' / 'workspaces' / WORKSPACE).exists()

    def unmerged(self) -> None:
        assert self.forge.requests[PULL].state == 'OPEN'
        assert self.dispatches()

    def dispatches(self) -> tuple[record.Dispatch, ...]:
        return record.dispatches(ISSUE, self.forge.comments(ISSUE))

    def sibling(self) -> brief.Brief:
        """Another slice of the issue claimed beside the merging one, with a workspace of its own; its brief."""
        _ = run(self.checkout, 'jj', 'workspace', 'add', '-r', 'main', f'.claude/workspaces/{SIBLING}')
        front = f'issue: {ISSUE}\nrole: builder\ndone: Its slice lands.\nowned: [other.txt]\ncloses: false\n'
        sibling = _brief(self.checkout.parent, f'---\n{front}workspace: {SIBLING}\nbranch: {SIBLING_BRANCH}\n---\n')
        _ = claim.claim(self.forge, claim.Dispatch(sibling, SESSION), ISSUE)
        return sibling


def _brief(directory: Path, text: str) -> brief.Brief:
    path = directory / 'brief.md'
    _ = path.write_text(text)
    return brief.read(path.read_bytes())


#: What a brief says of its role and its pull request: a builder's, and a design's by the branch and by the number.
BUILDER = f'role: builder\nbranch: {BRANCH}'
DESIGN_BY_BRANCH = f'role: design\nbranch: {BRANCH}'
DESIGN_BY_NUMBER = f'role: design\npr: {PULL}'

#: A line the builder's work adds to `shared.txt`, as two changes each add one word-list entry.
ENTRY = 'shared.txt at the base\nan entry\n'


def _pushed(entry: bool, directory: Path) -> None:
    """The repositories of `_world`: the builder's workspace, its work, and its push, and then the move of `main`."""
    remote, checkout = plain(directory)
    workspace = checkout / '.claude' / 'workspaces' / WORKSPACE
    _ = run(checkout, 'jj', 'workspace', 'add', '-r', 'main', str(workspace))
    _ = (workspace / 'work.txt').write_text('the work\n')
    if entry:
        _ = (workspace / 'shared.txt').write_text(ENTRY)
    _ = run(workspace, 'jj', 'commit', '-m', 'the work')
    _ = run(workspace, 'jj', 'git', 'push', '--named', f'{BRANCH}=@-')
    _ = remote.commit('main', 'base.txt', 'base.txt once main moved\n')


def _world(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    closes: bool = True,
    entry: bool = False,
    opener: str = BUILDER,
) -> World:
    """A remote whose `main` moved after the builder pushed its branch, and a claimed, reviewable pull request.

    `opener` is what the front matter of the dispatch that opened it says of its role and the pull request.

    With `entry`, the builder's work also adds `ENTRY`'s line to `shared.txt`.
    """
    alone(tmp_path, monkeypatch)
    remote, checkout = made_once(tmp_path, f'moved-{entry}', partial(_pushed, entry))
    reviewed = remote.ref(BRANCH)

    forge = RemoteForge(remote=remote)
    forge.add(ISSUE, 'area/ops', 'kind/task')
    forge.add(OTHER, 'area/ops', 'kind/task')
    front = f'issue: {ISSUE}\ndone: The merge lands.\nworkspace: {WORKSPACE}\n'
    built = _brief(
        tmp_path,
        f'---\n{front}{opener}\nowned: [work.txt]\ncloses: {str(closes).lower()}\n---\n',
    )
    _ = claim.claim(forge, claim.Dispatch(built, SESSION), ISSUE)
    line = (
        f'Closes Aetf/kluster-ops#{ISSUE}, closes Aetf/kluster-ops#{OTHER}'
        if closes
        else f'Refs Aetf/kluster-ops#{ISSUE}'
    )
    forge.requests[PULL] = PullRequest(PULL, 'dispatch: the merge', BODY.format(line=line), 'OPEN', BRANCH, '', '', ())
    reviewing = _brief(tmp_path, f'---\n{front}role: review\nowned: []\npr: {PULL}\n---\n')
    _ = claim.claim(forge, claim.Dispatch(reviewing, SESSION), ISSUE)
    built = products.Products(tmp_path / 'dispatch')
    return World(remote, checkout, forge, reviewed, built)


def _workspaces(world: World) -> list[str]:
    return run(world.checkout, 'jj', 'workspace', 'list', '-T', 'name ++ "\\n"').split()


def _build(world: World, workspace: str) -> Path:
    """The directory of the dispatch in `workspace`, holding an environment and a basetemp, each with a file."""
    directory = world.built.of(workspace)
    for inner in (directory / 'venv' / 'bin', directory / 'pytest' / 'test_a_case0'):
        inner.mkdir(parents=True)
        _ = (inner / 'built').write_text('')
    return directory


@pytest.mark.parametrize('workspace', ['standing', 'forgotten', 'removed'])
def test_a_merge_removes_the_directory_of_each_dispatch_it_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workspace: str
) -> None:
    """The dispatch's directory goes with its workspace, a directory a test left unwritable in it too.

    So does the directory of a dispatch whose workspace is removed already,
    and the workspace's own directory where a run stopped after forgetting it.
    """
    world = _world(tmp_path, monkeypatch)
    directory = _build(world, WORKSPACE)
    if workspace != 'standing':
        _ = run(world.checkout, 'jj', 'workspace', 'forget', WORKSPACE)
    if workspace == 'removed':
        shutil.rmtree(world.checkout / '.claude' / 'workspaces' / WORKSPACE)
    world.review(world.reviewed)
    unwritable = directory / 'pytest' / 'test_a_case0' / 'unwritable'
    unwritable.mkdir()
    _ = (unwritable / 'held').write_text('')
    unwritable.chmod(0o555)
    try:
        _ = world.merge()
    finally:
        if unwritable.is_dir():
            unwritable.chmod(0o755)

    world.landed()
    assert not directory.exists()


def test_a_merge_goes_on_past_a_directory_it_cannot_remove(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The directory is left with a warning that carries the reason, and the workspace goes all the same."""

    class Refusing(products.Products):
        def remove(self, workspace: str) -> None:
            raise products.NotRemoved(f'{self.of(workspace)} is left')

    world = _world(tmp_path, monkeypatch)
    directory = _build(world, WORKSPACE)
    world.built = Refusing(world.built.root)
    world.review(world.reviewed)

    _ = world.merge()

    world.landed()
    assert f'{directory} is left' in caplog.text


@pytest.mark.parametrize('name', ['', '.', '..', 'a/b', '../outside', '/absolute'])
def test_a_name_that_is_not_one_path_segment_names_no_directory(name: str) -> None:
    with pytest.raises(products.NameRefused):
        _ = products.Products(Path('/root-of-the-case')).of(name)


@pytest.mark.parametrize(('closes', 'remains'), [(True, None), (False, 'the live drill')], ids=['closes', 'refs'])
def test_a_reviewed_head_nobody_moved_lands_and_its_dispatch_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool, remains: str | None
) -> None:
    world = _world(tmp_path, monkeypatch, closes=closes)
    world.review(world.reviewed)

    merged = world.merge(remains=remains)

    world.landed()
    # Every issue the description closes and the forge left open is closed,
    # or the dispatch's own is told what remains.
    if closes:
        assert not world.forge.issue(ISSUE).open
        assert not world.forge.issue(OTHER).open
        assert world.forge.closed == [f'Closed by {merged.url}, merged through `dispatch merge`.'] * 2
    else:
        assert world.forge.issue(ISSUE).open
        assert world.forge.issue(OTHER).open
        assert world.forge.comments(ISSUE)[-2].body.endswith(f'What remains: {remains}')


@pytest.mark.parametrize('opener', [DESIGN_BY_BRANCH, DESIGN_BY_NUMBER], ids=['by-branch', 'by-number'])
def test_a_designs_pull_request_merges_and_its_dispatch_ends_as_a_builders_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opener: str
) -> None:
    """The close-out stops once the `end` record is posted, so a second merge finds the design among the ended."""
    world = _world(tmp_path, monkeypatch, opener=opener)
    built = _build(world, WORKSPACE)
    world.review(world.reviewed)
    world.forge.fail = {'relabel'}

    with pytest.raises(train.Stopped, match='close-out stopped'):
        _ = world.merge()
    assert not world.dispatches()
    _ = world.merge()

    world.landed()
    assert not built.exists()
    assert not world.forge.issue(ISSUE).open


def _abandoned_beside(world: World, session: str = SESSION) -> None:
    """A builder's dispatch of `session` on the merging branch, briefed to close the issue, that `abandon` ended."""
    front = _beside(world, 'b-abandoned', BRANCH, closes=True)
    ended = (record.Name('b-abandoned', BRANCH),)
    for posted in (
        record.Record(record.Event.CLAIM, session, front=front.front, brief=front.sha256),
        record.Record(record.Event.END, session, ends=ended),
    ):
        world.forge.comment(ISSUE, posted.render())


@pytest.mark.parametrize('failing', ['end-record', 'relabel'], ids=['before-the-end', 'after-the-end'])
@pytest.mark.parametrize('opener', [DESIGN_BY_BRANCH, DESIGN_BY_NUMBER], ids=['by-branch', 'by-number'])
def test_a_rerun_leaves_open_the_issue_a_refs_design_left_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opener: str, failing: str
) -> None:
    """A design lands the pull request beside an abandoned builder of its branch, which the second run reads first.

    What remains is the ready record's, which the second run is not told again.
    """
    world = _world(tmp_path, monkeypatch, closes=False, opener=opener)
    _abandoned_beside(world)
    world.review(world.reviewed)
    world.forge.fail = {failing}

    with pytest.raises(train.Stopped, match='close-out stopped'):
        _ = world.merge(remains='the rest')
    assert world.forge.issue(ISSUE).open
    _ = world.merge()

    world.landed()
    assert world.forge.issue(ISSUE).open
    [said] = [c for c in world.forge.comments(ISSUE) if 'What remains:' in c.body]
    assert said.body.endswith('merged, and leaves this issue open. What remains: the rest')
    # So `dispatch listen` tells no session of its own landing.
    assert signs.address(said)[0] == SESSION


def test_a_close_out_told_what_remains_says_that_and_not_what_the_ready_record_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, closes=False)
    world.forge.comment(ISSUE, ready.Ready(SESSION, PULL, world.reviewed, remains='all of it').render())
    world.forge.merge_by_hand(PULL)

    _ = world.merge(remains='the rest')

    [said] = [c.body for c in world.forge.comments(ISSUE) if 'What remains:' in c.body]
    assert said.endswith('What remains: the rest')


def test_a_pull_request_merged_by_hand_is_closed_out_on_what_its_holder_says_remains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No ready record stands, so nothing but the command line says what remains."""
    world = _world(tmp_path, monkeypatch, closes=False)
    world.forge.merge_by_hand(PULL)

    with pytest.raises(claim.Refused) as refused:
        _ = world.merge()
    assert [r.precondition for r in refused.value.refusals] == [claim.Precondition.REMAINS]
    _ = world.merge(remains='the rest')

    assert not world.dispatches()


def test_a_rerun_leaves_open_the_issue_whatever_a_design_claimed_since_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The later design names the merged pull request, is live, and is briefed to close the issue."""
    world = _world(tmp_path, monkeypatch, closes=False, opener=DESIGN_BY_NUMBER)
    world.review(world.reviewed)
    _ = world.merge(remains='the rest')
    front = (
        f'issue: {ISSUE}\ndone: It lands.\nworkspace: tl-later\n{DESIGN_BY_NUMBER}\nowned: [other.txt]\ncloses: true\n'
    )
    later = _brief(tmp_path, f'---\n{front}---\n')
    _ = claim.claim(world.forge, claim.Dispatch(later, SESSION), ISSUE)

    _ = world.merge(remains='the rest')

    assert world.forge.issue(ISSUE).open


@pytest.mark.parametrize('failing', ['end-record', 'relabel'], ids=['before-the-end', 'after-the-end'])
def test_the_session_that_merged_finishes_its_close_out_beside_another_sessions_abandoned_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    world = _world(tmp_path, monkeypatch, opener=DESIGN_BY_NUMBER)
    _abandoned_beside(world, 'session-of-another-dispatcher')
    world.review(world.reviewed)
    world.forge.fail = {failing}

    with pytest.raises(train.Stopped, match='close-out stopped'):
        _ = world.merge()
    _ = world.merge()

    world.landed()


@pytest.mark.parametrize('posted', [False, True], ids=['no-record', 'a-record-of-its-own'])
def test_a_merged_pull_request_with_no_ready_record_of_its_holders_is_closed_out_by_its_holder_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, posted: bool
) -> None:
    """Another session's dispatch opened it, and it was merged by hand."""
    world = _world(tmp_path, monkeypatch)
    held = world.forge.issues_[ISSUE]
    held.comments[:] = [
        replace(c, body=c.body.replace(SESSION, 'session-of-another-dispatcher')) for c in held.comments
    ]
    if posted:
        world.forge.comment(ISSUE, ready.Ready(SESSION, PULL, world.reviewed).render())
    world.forge.merge_by_hand(PULL)

    with pytest.raises(claim.Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [claim.Precondition.NOT_HELD]
    assert world.dispatches()


def _moved(world: World) -> None:
    _ = world.remote.commit(BRANCH, 'work.txt', 'the work, as someone else pushed it\n')
    world.review(world.reviewed)


def _moved_and_fetched(text: str) -> Callable[[World], None]:
    """Someone else's push of `text` over the reviewed work, which the dispatcher's routine fetch brought in."""

    def arrange(world: World) -> None:
        _ = world.remote.commit(BRANCH, 'work.txt', text)
        _ = run(world.checkout, 'jj', 'git', 'fetch')
        world.review(world.reviewed)

    return arrange


def _named_out_of_the_store(world: World) -> None:
    world.reviewed = 'ab' * 20
    world.review(world.reviewed)


def _built_below(world: World, *command: str, path: str, text: str) -> None:
    """The builder's next push: `text` at `path`, committed with the `jj` command given, under the reviewed work."""
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    _ = (workspace / path).write_text(text)
    _ = run(workspace, 'jj', *command)
    _ = run(workspace, 'jj', 'git', 'push', '--bookmark', BRANCH)


def _its_first_commit_amended(world: World) -> None:
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    _ = (workspace / 'second.txt').write_text('the second commit of the work\n')
    _ = run(workspace, 'jj', 'commit', '-m', 'the second commit')
    _ = run(workspace, 'jj', 'bookmark', 'set', BRANCH, '-r', '@-')
    _ = run(workspace, 'jj', 'git', 'push', '--bookmark', BRANCH)
    world.reviewed = world.head()
    world.review(world.reviewed)
    _built_below(world, 'squash', '--into', f'{BRANCH}-', '-u', path='later.txt', text='unreviewed\n')


def _a_draft(world: World) -> None:
    world.review(world.reviewed)
    world.forge.requests[PULL] = replace(world.forge.requests[PULL], draft=True)


def _into_another_branch(world: World) -> None:
    world.review(world.reviewed)
    world.forge.requests[PULL] = replace(world.forge.requests[PULL], into=SIBLING_BRANCH)


def _reviewed_earlier(world: World) -> None:
    # The review read the round before the builder's latest.
    world.review('0123456789ab' + world.reviewed[12:])


def _moved_under_a_colon_heading(world: World) -> None:
    # A review headed `Review:` names the head, so only the moved head is refused.
    _ = world.remote.commit(BRANCH, 'work.txt', 'the work, as someone else pushed it\n')
    world.review(world.reviewed, '## Review: style angle')


def _reviewed_under_another_heading(world: World) -> None:
    # A heading that only opens with the word is no review's.
    world.review(world.reviewed, '## Review answers')


def _closing_under_records_that_do_not_read(world: World) -> None:
    # The description closes #918 too, which is claimed and whose record has no block to read.
    world.forge.relabel(OTHER, add=[ledger.CLAIMED])
    world.forge.comment(OTHER, f'{record.HEADING}\n\nA record with no block.')
    world.review(world.reviewed)


def _closing_beside_a_sibling(world: World) -> None:
    # The merge would close the issue another slice is still building under.
    _ = world.sibling()
    world.review(world.reviewed)


@pytest.mark.parametrize(
    ('arrange', 'precondition'),
    [
        (_moved, claim.Precondition.HEAD),
        # The same change to `git patch-id`, which ignores whitespace: a
        # space taken out, and the line indented, which in Python moves a
        # statement into or out of a block.
        (_moved_and_fetched('thework\n'), claim.Precondition.HEAD),
        (_moved_and_fetched('    the work\n'), claim.Precondition.HEAD),
        (_its_first_commit_amended, claim.Precondition.HEAD),
        (_a_draft, claim.Precondition.CLOSED),
        (_into_another_branch, claim.Precondition.CLOSED),
        (_reviewed_earlier, claim.Precondition.REVIEW),
        (_moved_under_a_colon_heading, claim.Precondition.HEAD),
        (_reviewed_under_another_heading, claim.Precondition.REVIEW),
        (_named_out_of_the_store, claim.Precondition.HEAD),
        (_closing_beside_a_sibling, claim.Precondition.OTHERS_LIVE),
        (_closing_under_records_that_do_not_read, claim.Precondition.RECORD_UNREADABLE),
    ],
    ids=[
        'moved-head',
        'moved-head-without-a-space',
        'moved-head-indented',
        'its-first-commit-amended',
        'a-draft',
        'into-another-branch',
        'unreviewed-head',
        'moved-head-under-a-colon-review',
        'review-answers-is-no-review',
        'head-out-of-the-store',
        'closes-beside-another',
        'closes-unreadable',
    ],
)
def test_a_merge_is_refused_before_it_changes_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arrange: Callable[[World], None], precondition: claim.Precondition
) -> None:
    world = _world(tmp_path, monkeypatch)
    arrange(world)
    branch, main = world.remote.ref(BRANCH), world.remote.ref('main')

    with pytest.raises(claim.Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [precondition]
    assert (world.remote.ref(BRANCH), world.remote.ref('main')) == (branch, main)
    assert world.forge.requests[PULL].state == 'OPEN'
    assert world.dispatches()


def test_a_commit_put_under_the_reviewed_one_does_not_land_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewed commit is as it was, on something no review read, and lands on `main` alone."""
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    _built_below(world, 'squash', '-B', BRANCH, '-m', 'under it', path='later.txt', text='unreviewed\n')

    _ = world.merge()

    world.landed()
    assert 'later.txt' not in run(world.remote.bare, 'git', 'ls-tree', '--name-only', 'main').split()


def _claim_other(world: World) -> None:
    """A builder dispatch on #918, which the description closes beside the dispatch's own issue."""
    front = f'issue: {OTHER}\nrole: builder\ndone: Its work lands.\nowned: [other.txt]\ncloses: true\n'
    other = _brief(world.checkout.parent, f'---\n{front}workspace: b-918\nbranch: b-918-work\n---\n')
    _ = claim.claim(world.forge, claim.Dispatch(other, SESSION), OTHER)


def test_the_close_out_of_a_merged_pull_request_leaves_another_issue_open_under_its_live_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Merged outside `dispatch merge`, its keywords not fired: the close-out closes its own issue and not #918."""
    world = _world(tmp_path, monkeypatch)
    _claim_other(world)
    world.forge.merge_by_hand(PULL)

    _ = world.merge()

    assert not world.forge.issue(ISSUE).open
    assert world.forge.issue(OTHER).open
    assert [d.name.workspace for d in record.dispatches(OTHER, world.forge.comments(OTHER))] == ['b-918']


def test_a_merge_does_not_close_another_issue_under_its_live_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Aetf/kluster-ops#950: the description closes #918 too, where another builder is still at work."""
    world = _world(tmp_path, monkeypatch)
    _claim_other(world)
    world.review(world.reviewed)
    main = world.remote.ref('main')

    with pytest.raises(claim.Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [claim.Precondition.OTHERS_LIVE]
    assert f'#{OTHER}' in refused.value.refusals[0].detail
    assert world.remote.ref('main') == main
    assert world.forge.issue(OTHER).open

    _ = claim.abandon(world.forge, OTHER, SESSION, None, dispatch='b-918')
    _ = world.merge()

    world.landed()
    assert not world.forge.issue(OTHER).open


def test_a_merge_ends_its_own_dispatch_and_leaves_the_issues_other_one_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Aetf/kluster-ops#949: one slice of #917 merged, and the close-out ended every slice and removed its workspace."""
    world = _world(tmp_path, monkeypatch, closes=False)
    sibling = world.sibling()
    built = _build(world, SIBLING)
    world.review(world.reviewed)

    _ = world.merge(remains='the other slices')

    assert [d.name.workspace for d in world.dispatches()] == [SIBLING]
    assert ledger.CLAIMED in world.forge.issue(ISSUE).labels
    assert WORKSPACE not in _workspaces(world) and SIBLING in _workspaces(world)
    assert (world.checkout / '.claude' / 'workspaces' / SIBLING).is_dir()
    assert built.is_dir()
    # Every reader of the ledger still holds the other slice live: the claim
    # amends it, the hooks pass its spawn, report and pull request, the gates
    # find its dispatch, and the audit finds its workspace named.
    assert not claim.check(world.forge, claim.Dispatch(sibling, SESSION), ISSUE).refusals
    assert isinstance(hooks.dispatch_record(world.forge, sibling), record.Record)
    body = tmp_path / 'sibling.md'
    _ = body.write_text(BODY.format(line=f'Refs Aetf/kluster-ops#{ISSUE}'))
    opening = f'gh pr create --repo Aetf/kluster --head {SIBLING_BRANCH} --title "the slice" --body-file {body}'
    assert hooks.pr_create(hooks.Event({'command': opening}, agent_type=hooks.BUILDER), world.forge) is None
    pull = PullRequest(PULL + 1, 'the slice', body.read_text(), 'OPEN', SIBLING_BRANCH, '', '', ())
    assert prcheck.dispatched(world.forge, pull).opener.name.workspace == SIBLING
    found = audit.audit(world.forge, _workspaces(world), world.built)
    assert not [f for f in found if f.anomaly is audit.Anomaly.WORKSPACE_WITHOUT_RECORD]


def _beside(world: World, workspace: str, branch: str, closes: bool) -> brief.Brief:
    """The brief of another builder dispatch on the issue, in `workspace` on `branch`, not claimed yet."""
    front = f'issue: {ISSUE}\nrole: builder\ndone: Its work lands.\nowned: [other.txt]\ncloses: {str(closes).lower()}\n'
    return _brief(world.checkout.parent, f'---\n{front}workspace: {workspace}\nbranch: {branch}\n---\n')


def _claim_beside(world: World, workspace: str, branch: str, closes: bool) -> brief.Brief:
    """`_beside`'s dispatch, claimed; its brief."""
    beside = _beside(world, workspace, branch, closes)
    _ = claim.claim(world.forge, claim.Dispatch(beside, SESSION), ISSUE)
    return beside


def test_a_merge_leaves_a_workspace_a_live_dispatch_still_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two dispatches share a workspace on different branches, and one merges."""
    world = _world(tmp_path, monkeypatch, closes=False)
    _ = _claim_beside(world, WORKSPACE, 'b-917-other', closes=False)
    built = _build(world, WORKSPACE)
    world.review(world.reviewed)

    _ = world.merge(remains='the other branch')

    assert [d.name.branch for d in world.dispatches()] == ['b-917-other']
    assert WORKSPACE in _workspaces(world)
    assert built.is_dir()


def _unreadable_record(world: World) -> None:
    world.forge.comment(ISSUE, f'{record.HEADING}\n\nA record with no block.')


@pytest.mark.parametrize(
    'lands',
    [World.sibling, _claim_other, _unreadable_record],
    ids=['a-dispatch-on-its-issue', 'a-dispatch-on-another-issue-it-closes', 'a-record-that-does-not-read'],
)
def test_what_lands_in_the_wait_on_an_issue_the_merge_closes_leaves_it_unmerged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lands: Callable[[World], object]
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.forge.keywords = True
    world.review(world.reviewed)
    world.forge.clock.in_pause = [lambda: lands(world)]

    with pytest.raises((LeftOut, train.Stopped)):
        _ = world.merge()

    assert not world.moves()
    assert world.forge.requests[PULL].state == 'OPEN'
    assert world.forge.issue(ISSUE).open and world.forge.issue(OTHER).open


def test_a_dispatch_claimed_as_main_moves_first_leaves_it_unmerged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The move of `main` is refused, since it moved already, and the next round reads the claim."""
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)

    def moves_and_claims() -> None:
        _ = world.remote.commit('main', 'between.txt', 'another merge\n')
        _ = world.sibling()

    world.forge.before_merge = moves_and_claims

    with pytest.raises(LeftOut):
        _ = world.merge()

    assert not world.moves()
    world.unmerged()


def _claim_past_its_check(world: World, late: brief.Brief) -> None:
    """The record of a claim whose check passed before the pull request merged."""
    raced = record.Record(record.Event.CLAIM, SESSION, front=late.front, brief=late.sha256)
    world.forge.comment(ISSUE, raced.render())


@pytest.mark.parametrize('late', [False, True], ids=['as-it-merges', 'after-the-end-record'])
def test_a_dispatch_claimed_while_the_merge_runs_keeps_the_label_and_its_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    """The raced dispatch works in the workspace the merge would remove.

    `late` is a claim whose checks passed before the merge's `end` record and
    whose own record lands after it.
    """
    world = _world(tmp_path, monkeypatch, closes=False)
    built = _build(world, WORKSPACE)
    world.review(world.reviewed)
    if late:
        beside = _beside(world, WORKSPACE, 'b-917-other', closes=False)
        world.forge.after_end = lambda: _claim_past_its_check(world, beside)
    else:
        world.forge.before_merge = lambda: _claim_beside(world, WORKSPACE, 'b-917-other', closes=False)

    _ = world.merge(remains='the other branch')

    assert world.forge.requests[PULL].state == 'MERGED'
    assert ledger.CLAIMED in world.forge.issue(ISSUE).labels
    assert [d.name.branch for d in world.dispatches()] == ['b-917-other']
    assert WORKSPACE in _workspaces(world)
    assert built.is_dir()
    # The issue's next claim finds the label, so it starts no run that would end the raced dispatch.
    _ = world.sibling()
    assert [d.name.branch for d in world.dispatches()] == ['b-917-other', SIBLING_BRANCH]


@pytest.mark.parametrize('late', [False, True], ids=['as-it-merges', 'after-the-end-record'])
@pytest.mark.parametrize('keywords', [False, True], ids=['left-open', 'closed-by-the-keyword'])
def test_an_issue_ends_open_under_a_dispatch_claimed_as_the_pull_request_merges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keywords: bool, late: bool
) -> None:
    """The claim lands once nothing is left to read before the merge.

    Where it lands after the `end` record, the issue is closed by then,
    by the keyword or by the close-out itself.
    """
    world = _world(tmp_path, monkeypatch)
    world.forge.keywords = keywords
    world.review(world.reviewed)
    if late:
        beside = _beside(world, SIBLING, SIBLING_BRANCH, closes=False)
        world.forge.after_end = lambda: _claim_past_its_check(world, beside)
    else:
        world.forge.before_merge = world.sibling

    _ = world.merge()

    assert world.forge.issue(ISSUE).open
    assert not world.forge.issue(OTHER).open
    assert [d.name.workspace for d in world.dispatches()] == [SIBLING]


def _second_angle(world: World) -> brief.Brief:
    """The brief of another review of the pull request, not claimed yet."""
    front = f'issue: {ISSUE}\nrole: review\ndone: A second angle is read.\nowned: []\npr: {PULL}\n'
    return _brief(world.checkout.parent, f'---\n{front}workspace: r-917-style\n---\n')


def test_a_review_of_the_pull_request_claimed_after_its_end_record_does_not_reopen_the_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    angle = _second_angle(world)
    world.forge.after_end = lambda: _claim_past_its_check(world, angle)

    _ = world.merge()

    assert not world.forge.issue(ISSUE).open


def test_a_review_of_the_pull_request_claimed_while_the_merge_runs_ends_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    angle = _second_angle(world)
    world.forge.clock.in_pause = [lambda: claim.claim(world.forge, claim.Dispatch(angle, SESSION), ISSUE)]

    _ = world.merge()

    world.landed()


@pytest.mark.parametrize('late', [False, True], ids=['as-it-merges', 'after-the-end-record'])
def test_a_record_posted_while_the_merge_runs_that_does_not_read_stops_the_close_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    """Nothing says what is live, so the label and the workspace stay; once it is taken away, a second merge ends it."""
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)

    if late:
        world.forge.after_end = lambda: _unreadable_record(world)
    else:
        world.forge.before_merge = lambda: _unreadable_record(world)

    with pytest.raises(train.Stopped, match='close-out stopped'):
        _ = world.merge()

    assert world.forge.requests[PULL].state == 'MERGED'
    assert ledger.CLAIMED in world.forge.issue(ISSUE).labels
    assert WORKSPACE in _workspaces(world)

    _ = world.forge.issues_[ISSUE].comments.pop()
    _ = world.merge()
    world.landed()


def test_a_merge_ends_every_dispatch_on_its_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The branch dispatched again in a fresh workspace after the first one's agent died: both end with its merge."""
    world = _world(tmp_path, monkeypatch)
    again = _claim_beside(world, 'b-917-again', BRANCH, closes=True)
    body = tmp_path / 'again.md'
    _ = body.write_text(BODY.format(line=f'Closes Aetf/kluster-ops#{ISSUE}'))
    opening = f'gh pr create --repo Aetf/kluster --head {BRANCH} --title "the work" --body-file {body}'
    assert hooks.pr_create(hooks.Event({'command': opening}, agent_type=hooks.BUILDER), world.forge) is None
    assert isinstance(hooks.dispatch_record(world.forge, again), record.Record)
    world.review(world.reviewed)

    _ = world.merge()

    world.landed()


def test_a_record_that_leaves_its_issue_open_needs_what_remains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, closes=False)
    world.review(world.reviewed)

    with pytest.raises(claim.Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [claim.Precondition.REMAINS]


def test_a_change_whose_hunk_main_already_carries_lands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Rebased, the commit adds one hunk fewer than the review read, and is an exact rebase of it all the same."""
    world = _world(tmp_path, monkeypatch, entry=True)
    world.review(world.reviewed)
    _ = world.remote.commit('main', 'shared.txt', ENTRY)

    _ = world.merge()

    world.landed()
    assert run(world.remote.bare, 'git', 'show', f'{world.remote.ref("main")}:shared.txt') == ENTRY


def test_a_fold_lands_once_a_review_names_its_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It gives the tree that was reviewed, by commits no review read until then."""
    world = _world(tmp_path, monkeypatch)
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    _ = (workspace / 'review.txt').write_text('the fix round\n')
    _ = run(workspace, 'jj', 'commit', '-m', 'the fix round')
    _ = run(workspace, 'jj', 'bookmark', 'set', BRANCH, '-r', '@-')
    _ = run(workspace, 'jj', 'git', 'push', '--bookmark', BRANCH)
    world.reviewed = world.head()
    world.review(world.reviewed)
    _ = run(world.checkout, 'jj', 'squash', '--from', BRANCH, '--into', f'{BRANCH}-', '-m', 'the work')
    _ = run(world.checkout, 'jj', 'git', 'push', '--bookmark', BRANCH)

    with pytest.raises(claim.Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [claim.Precondition.HEAD]
    world.unmerged()

    world.reviewed = world.head()
    world.review(world.reviewed)
    _ = world.merge()

    assert world.moves()


def test_a_commit_is_rebuilt_the_same_whatever_the_machine_sets_of_a_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commit moves a file that `main` has edited since, which a merge that follows no rename has as a conflict."""
    world = _world(tmp_path, monkeypatch)
    onto = world.remote.commit('main', 'shared.txt', 'line\n' * 20 + 'as main has it\n')
    _ = world.remote.commit('main', 'shared.txt', 'line\n' * 20)
    other = world.remote.other
    _ = run(other, 'git', 'mv', 'shared.txt', 'moved.txt')
    _ = run(other, 'git', 'commit', '-q', '-m', 'the move')
    _ = run(other, 'git', 'push', '-q', 'origin', 'HEAD:moves')
    _ = run(world.checkout, 'jj', 'git', 'fetch')
    repository, moves = merge.Jj(world.checkout), [world.remote.ref('moves')]

    built = repository.rebuild(moves, onto)
    for setting, value in (('merge.renames', 'false'), ('diff.renames', 'false'), ('merge.renameLimit', '1')):
        _ = run(world.checkout, 'git', 'config', setting, value)

    assert built is not None
    assert repository.rebuild(moves, onto) == built


def test_a_signed_commit_is_rebuilt_with_all_but_its_signature(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A signature signs the tree and the parent too, which a rebase changes, so it cannot be kept."""
    world = _world(tmp_path, monkeypatch)
    signature = 'gpgsig -----BEGIN SSH SIGNATURE-----\n U1NIU0lHAAAAAQ\n -----END SSH SIGNATURE-----\n'
    raw = run(world.remote.bare, 'git', 'cat-file', 'commit', world.reviewed)
    headers, _, message = raw.partition('\n\n')
    signed = tmp_path / 'signed'
    _ = signed.write_text(f'{headers}\n{signature}\n{message}')
    commit = run(world.checkout, 'git', 'hash-object', '-t', 'commit', '-w', str(signed)).strip()
    _ = run(world.checkout, 'jj', 'git', 'fetch')
    repository = merge.Jj(world.checkout)

    rebuilt = repository.rebuild([commit], repository.main())

    assert rebuilt == repository.rebuild([world.reviewed], repository.main())
    assert rebuilt is not None
    now = run(world.checkout, 'git', 'cat-file', 'commit', rebuilt)
    assert now.partition('\n\n')[2] == message
    assert now.split('\nauthor ')[1] == raw.split('\nauthor ')[1]


@pytest.mark.parametrize(
    ('closes', 'failing'), [(True, 'relabel'), (False, 'end-record')], ids=['after-the-end', 'before-the-end']
)
def test_a_close_out_that_stopped_is_finished_by_merging_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool, failing: str
) -> None:
    world = _world(tmp_path, monkeypatch, closes=closes)
    world.review(world.reviewed)
    world.forge.fail = {failing}
    remains = None if closes else 'the live drill'

    with pytest.raises(train.Stopped, match='close-out stopped'):
        _ = world.merge(remains=remains)
    assert world.forge.requests[PULL].state == 'MERGED'
    _ = world.merge(remains=remains)

    world.landed()
    bodies = [c.body for c in world.forge.comments(ISSUE)]
    assert sum(body.startswith(record.HEADING) and '"event": "end"' in body for body in bodies) == 1
    assert sum('What remains:' in body for body in bodies) == (0 if closes else 1)
    assert len(world.forge.closed) == (2 if closes else 0)


def _red_preview(files: frozenset[str]) -> tuple[str, ...]:
    return (RED_PREVIEW,)


@pytest.mark.parametrize('previewing', [0, 300], ids=['with-the-checks', 'after-the-checks'])
def test_a_red_stack_preview_leaves_it_out_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, previewing: float
) -> None:
    """Only the run on the `main` that moved is red, which no run of the builder's had said."""
    world = _world(tmp_path, monkeypatch)
    world.forge.previewing = previewing
    world.review(world.reviewed)
    _ = world.remote.commit('main', 'moved.txt', 'what breaks the preview\n')
    world.forge.fails = lambda files: (RED_PREVIEW,) if 'moved.txt' in files else ()

    with pytest.raises(LeftOut) as left:
        _ = world.merge()

    assert RED_PREVIEW in str(left.value) and RUN in str(left.value)
    assert not world.moves()
    world.unmerged()


def _ends(world: World) -> list[record.Record]:
    """The `end` records on the dispatch's issue."""
    parsed = [record.parse(ISSUE, c) for c in world.forge.comments(ISSUE)]
    return [r for r in parsed if r is not None and r.event is record.Event.END]


def test_a_red_preview_merges_on_the_operators_word_naming_it_which_the_end_record_quotes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    world.forge.fails = _red_preview
    word = 'The k8s-base preview is red on the provider outage; merge it.'

    _ = world.merge(word=word, past=[RED_PREVIEW])

    world.landed()
    [ended] = _ends(world)
    assert ended.waiver is not None and ended.waiver.quote == word
    [passed] = ended.waiver.passed
    assert RED_PREVIEW in passed and RUN in passed


def test_a_word_naming_another_preview_leaves_it_out_naming_the_red_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The word is about one stack's outage, and another stack's preview is red.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    world.forge.fails = _red_preview

    with pytest.raises(LeftOut, match=re.escape(RED_PREVIEW)):
        _ = world.merge(word='The dns preview is red on the Cloudflare outage; merge it.', past=['preview (dns)'])

    assert not world.moves()
    world.unmerged()


@pytest.mark.parametrize(
    ('word', 'refusal'), [('  ', claim.WordRefused), (None, merge.NoWord)], ids=['blank-word', 'past-without-a-word']
)
def test_a_word_that_licenses_nothing_is_refused_before_anything_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, word: str | None, refusal: type[Exception]
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    world.forge.fails = _red_preview
    branch, main = world.remote.ref(BRANCH), world.remote.ref('main')

    with pytest.raises(refusal):
        _ = world.merge(word=word, past=[RED_PREVIEW])

    assert (world.remote.ref(BRANCH), world.remote.ref('main')) == (branch, main)
    world.unmerged()


def test_the_end_record_of_a_merge_by_hand_quotes_the_word_it_is_closed_out_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.forge.merge_by_hand(PULL)
    world.forge.fails = _red_preview
    world.forge.clock.now += timedelta(seconds=TAKES)
    word = "The preview's credential is missing; merge it."

    _ = world.merge(word=word, past=[RED_PREVIEW])

    [ended] = _ends(world)
    assert ended.waiver is not None and ended.waiver.quote == word
    [passed] = ended.waiver.passed
    assert RED_PREVIEW in passed


#: A session that holds nothing here.
ELSEWHERE = 'session-of-another-machine'


class Died(BaseException):
    """The command's process ending where it stands, which no handler of its own runs after."""


@pytest.mark.parametrize('keywords', [False, True], ids=['left-open', 'closed-by-the-forge'])
@pytest.mark.parametrize('closes', [True, False], ids=['closes', 'refs'])
def test_a_close_out_that_dies_after_any_write_is_finished_by_another_session_with_no_write_made_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool, keywords: bool
) -> None:
    """Each run dies as the first write it makes is made, so every write is one that some run died after.

    Every run after the first is another session's, on a machine whose
    repository holds none of the commits, and lands the queue. The audit names
    the close-out as owed until the last write.
    """
    world = _world(tmp_path, monkeypatch, closes=closes)
    world.review(world.reviewed)
    world.forge.keywords = keywords
    world.forge.fails = _red_preview
    word = 'The k8s-base preview is red on the provider outage; merge it.'
    elsewhere = merge.Jj(cloned(world.remote, 'elsewhere'))
    built = _build(world, WORKSPACE)
    made: list[str] = []

    def dies(what: str) -> None:
        if world.forge.requests[PULL].state == 'MERGED':
            made.append(what)
            raise Died

    world.forge.after_write = dies
    with pytest.raises(Died):
        _ = world.merge(remains=None if closes else 'the live drill', word=word, past=[RED_PREVIEW])
    built_there = products.Products(tmp_path / 'dispatch-elsewhere')
    for _ in range(20):
        found = audit.audit(world.forge, _workspaces(world), world.built)
        owed = [f for f in found if f.anomaly is audit.Anomaly.CLOSE_OUT_OWED]
        assert [f'#{PULL}' in f.about for f in owed] == ([True] if PULL in world.forge.queue else [])
        # What a dispatch has on disk is named for removal once it has ended, and not as its issue closes.
        assert any(WORKSPACE in f.about for f in found) == (not world.dispatches())
        try:
            wait = world.forge.clock.wait()
            _ = train.land(world.forge, elsewhere, ELSEWHERE, wait=wait, built=built_there, rules={})
        except Died:
            continue
        break
    else:
        pytest.fail('no run was left with nothing to write')

    assert len(set(made)) == len(made)
    assert made[-1] == f'unlabel pull request #{PULL}'
    assert not world.dispatches()
    assert not ledger.claimed(world.forge.issue(ISSUE))
    for issue in (ISSUE, OTHER):
        assert world.forge.issue(issue).open is not closes
        closing = [c for c in world.forge.comments(issue) if c.body.startswith('Closed by')]
        assert len(closing) == (1 if closes and not keywords else 0)
    [ended] = _ends(world)
    assert ended.waiver is not None and ended.waiver.quote == word
    remaining = [c.body for c in world.forge.comments(ISSUE) if 'What remains:' in c.body]
    assert [body.endswith('the live drill') for body in remaining] == ([] if closes else [True])
    # What stands on this machine's disk is this machine's to remove.
    assert WORKSPACE in _workspaces(world) and built.exists()
    world.forge.after_write = None
    # Queued again here, by a session that says nothing of it, its close-out has the disk alone left.
    before = world.forge.comments(ISSUE)
    _ = world.merge()
    world.landed()
    assert not built.exists() and world.forge.comments(ISSUE) == before


def _shown(comment: Comment) -> str:
    """The brief that a claim's record shows, copied out of the comment as a reader does."""
    opened = comment.body.partition('~~~markdown\n')[2]
    return opened.partition('\n~~~\n')[0]


def test_a_reviewed_pull_request_is_handed_over_and_landed_from_the_forge_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review was dispatched by the session that let go, and is of the head."""
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    claimed = _shown(world.forge.comments(ISSUE)[0])
    _ = claim.abandon(world.forge, ISSUE, SESSION, None, note='reviewed, and not queued')

    taken = claim.Dispatch(brief.read(claimed.encode()), ELSEWHERE)
    _ = claim.claim(world.forge, taken, ISSUE)
    _ = world.merge(repository=merge.Jj(cloned(world.remote, 'elsewhere')), session=ELSEWHERE)

    assert 'reviewed, and not queued' in _ended_by(world, SESSION)
    assert world.forge.requests[PULL].state == 'MERGED'
    assert not world.dispatches()


def _ended_by(world: World, session: str) -> str:
    """The body of the one `end` record of `session`."""
    [ended] = [
        c.body
        for c in world.forge.comments(ISSUE)
        if (read := record.parse(ISSUE, c)) is not None and (read.event, read.session) == (record.Event.END, session)
    ]
    return ended


def test_work_goes_on_under_another_branch_from_a_copy_while_the_old_one_stands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """dispatch.md §2.1: a review has read the old head, whose pull request is closed, and nobody deletes its branch."""
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    _ = claim.abandon(world.forge, ISSUE, SESSION, None)
    world.forge.requests[PULL] = replace(world.forge.requests[PULL], state='CLOSED')
    there, branch = cloned(world.remote, 'elsewhere'), 'b-917-goes-on'
    _ = run(there, 'jj', 'duplicate', f'main@origin..{BRANCH}@origin', '--onto', 'main@origin')
    _ = run(there, 'jj', 'new', 'heads(~::remote_bookmarks() ~ empty())', '-m', 'the rest of it')
    _ = (there / 'rest.txt').write_text('the rest\n')
    _ = run(there, 'jj', 'git', 'push', '--named', f'{branch}=@')
    head = world.remote.ref(branch)
    front = f'issue: {ISSUE}\ndone: It lands.\nworkspace: b-917-on\ncloses: true\nbranch: {branch}\n'
    for role in ('role: builder\nowned: [work.txt, rest.txt]', f'role: review\nowned: []\npr: {PULL + 1}'):
        taken = _brief(tmp_path, f'---\n{front}{role}\n---\n')
        _ = claim.claim(world.forge, claim.Dispatch(taken, ELSEWHERE), ISSUE)
    review = Comment(f'## Review\n\nReviewed head: `{head}`.', mine=True)
    old = world.forge.requests[PULL]
    world.forge.requests[PULL + 1] = replace(old, number=PULL + 1, state='OPEN', branch=branch, comments=(review,))

    merge.queue(world.forge, merge.Jj(there), merge.Asked.of(PULL + 1, head), ELSEWHERE)
    wait = world.forge.clock.wait()
    assert not train.land(world.forge, merge.Jj(there), ELSEWHERE, wait=wait, built=world.built, rules={})

    main = world.remote.ref('main')
    assert run(world.remote.bare, 'git', 'show', f'{main}:work.txt') == 'the work\n'
    assert run(world.remote.bare, 'git', 'show', f'{main}:rest.txt') == 'the rest\n'
    assert world.remote.ref(BRANCH) == world.reviewed


def _an_edit(workspace: Path) -> None:
    _ = (workspace / 'unlanded.txt').write_text('not pushed\n')


def _a_commit(workspace: Path) -> None:
    _an_edit(workspace)
    _ = run(workspace, 'jj', 'commit', '-m', 'not pushed')


@pytest.mark.parametrize('late', [False, True], ids=['before-the-rebase', 'after-the-rebase'])
@pytest.mark.parametrize('leaves', [_an_edit, _a_commit])
def test_a_workspace_that_holds_what_has_not_landed_is_left_with_its_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    leaves: Callable[[Path], None],
    late: bool,
) -> None:
    """What is made after the push of the rebuilt commit is in a workspace that `jj` calls stale."""
    world = _world(tmp_path, monkeypatch)
    built = _build(world, WORKSPACE)
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    world.review(world.reviewed)
    if not late:
        leaves(workspace)
    elif leaves is _an_edit:
        world.forge.clock.in_pause = [lambda: leaves(workspace)]
    else:

        def commits() -> None:
            _ = run(workspace, 'jj', 'workspace', 'update-stale')
            leaves(workspace)

        world.forge.clock.in_pause = [commits]

    _ = world.merge()

    assert not world.dispatches()
    assert WORKSPACE in _workspaces(world) and workspace.exists() and built.exists()
    assert f'left the workspace {WORKSPACE} standing' in caplog.text
    # The edit is in the repository, whichever commit holds it.
    held = run(world.checkout, 'jj', 'log', '-r', 'files("unlanded.txt")', '--no-graph', '-T', '"held\\n"')
    assert held


def test_a_workspace_moved_onto_a_later_main_than_the_landings_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its agent has fetched since `main` moved to what it built, and to another landing after that."""
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE

    def moves_on(what: str) -> None:
        if what.startswith('move main'):
            world.forge.after_write = None
            _ = world.remote.commit('main', 'later.txt', 'another landing\n')
            for command in (['workspace', 'update-stale'], ['git', 'fetch'], ['new', 'main@origin']):
                _ = run(workspace, 'jj', *command)

    world.forge.after_write = moves_on

    _ = world.merge()

    world.landed()


@pytest.mark.parametrize('case', ['open-blocker', 'closed-blocker', 'already-merged'])
def test_queueing_via_cli_warns_only_on_open_blockers_of_an_open_pull_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, case: str
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reviewed)
    blocker = OTHER + 1
    world.forge.add(blocker, 'area/ops', 'kind/task', title='waiting on reading')
    world.forge.link(blocker, ISSUE)
    if case == 'closed-blocker':
        world.forge.close(blocker, 'Done.')
    elif case == 'already-merged':
        world.forge.merge_by_hand(PULL)
    monkeypatch.setattr(cli, 'Gh', lambda: world.forge)
    monkeypatch.setattr(workstation, 'repo_root', lambda: world.checkout)
    monkeypatch.setenv(cli.SESSION, SESSION)

    with caplog.at_level(logging.INFO, logger='kluster.scripts.dispatch.cli'):
        code = cli.main(['merge', str(PULL), world.reviewed, '--queue'])

    assert code == cli.DONE
    assert PULL in world.forge.queue
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    if case == 'open-blocker':
        assert len(warnings) == 1
        assert f'#{PULL}' in warnings[0] and f'#{blocker}' in warnings[0] and f'#{ISSUE}' in warnings[0]
        assert 'waiting on reading' in warnings[0]
        assert 'waits for any session to land it' not in caplog.text
        assert 'stays in the queue until its blockers are closed' in caplog.text
    else:
        assert not warnings
        assert 'waits for any session to land it' in caplog.text
