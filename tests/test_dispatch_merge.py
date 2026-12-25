"""`dispatch merge` of one pull request, run with the pinned `jj` against `memory_forge`'s git remote and forge.

Every wait runs on a clock of the case's own, which only a pause advances. The
records are written by `dispatch claim` into the same forge. What several do
as one train is `test_dispatch_train`'s.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import pinned_tools
import pytest
from memory_forge import BODY, PASSED, PREVIEWED, RUN, Clock, Remote, RemoteForge, repositories, run

from kluster.scripts.dispatch import audit, brief, claim, hooks, ledger, prcheck, ready, record, train, turn
from kluster.scripts.dispatch.claim import Precondition, Refused
from kluster.scripts.dispatch.forge import Bucket, Check, Comment, ForgeError, Landing, Milestone, PullRequest
from kluster.scripts.dispatch.merge import Asked, Jj, PastRefused, Stopped
from kluster.scripts.dispatch.products import NameRefused, NotRemoved, Products

PARALLEL = 'Parallel — non-blocking'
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
#: The pull requests the merging one is stacked on, the lowest first.
LOWERS = (4901, 4902)


@pytest.fixture(scope='module', autouse=True)
def pinned_jj() -> None:
    """The pinned `jj`, refused when missing rather than skipped."""
    pinned_tools.require('jj')


@dataclass(frozen=True)
class FailingSecondFetch(Jj):
    """A checkout whose fetch fails on the second round, after the first round pushed."""

    fetches: list[bool] = field(default_factory=list[bool])

    def fetch(self) -> None:
        self.fetches.append(True)
        if len(self.fetches) == 2:
            raise ForgeError('the fetch failed')
        super().fetch()


@dataclass(frozen=True)
class FailingPush(Jj):
    """A checkout whose first push fails before it reaches the forge."""

    failed: list[bool] = field(default_factory=list[bool])

    def push(self, branches: Collection[str]) -> None:
        if not self.failed:
            self.failed.append(True)
            raise ForgeError('the push failed')
        super().push(branches)


@dataclass
class World:
    """The remote, the dispatcher's checkout, the forge, the head the builder reported, and the build roots."""

    remote: Remote
    checkout: Path
    forge: RemoteForge
    reported: str
    built: Products
    #: The reviewed head of each pull request the merging one is stacked on, the lowest first.
    lowers: list[str] = field(default_factory=list[str])

    def review(self, head: str, heading: str = '## Review (combined)') -> None:
        held = self.forge.requests[PULL]
        comment = Comment(f'{heading}\n\nReviewed head: `{head}`.\n\n**Verdict: approve.**', mine=True)
        self.forge.requests[PULL] = replace(held, comments=(*held.comments, comment))

    def merge(
        self,
        remains: str | None = None,
        repository: Jj | None = None,
        word: str | None = None,
        past: Sequence[str] = (),
        clock: Clock | None = None,
        session: str = SESSION,
    ) -> PullRequest:
        asked = Asked.of(PULL, self.reported, remains=remains, operator_word=word, past=past)
        repository, wait = repository or Jj(self.checkout), (clock or Clock()).wait()
        train.land(self.forge, repository, [asked], session, wait=wait, built=self.built)
        return self.forge.pull_request(PULL)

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
        _ = claim.claim(self.forge, claim.Dispatch(sibling, SESSION), ISSUE, frozenset({'AGENTS.md'}))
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
#: The line the builder's work adds to `shared.txt` where it is stacked.
UPPER = 'the line of the work\n'
#: The lines each lower pull request adds to `shared.txt`, a commit each.
_LINES = ('a line of {}\n', 'another line of {}\n')


def _shared(lowers: int) -> str:
    """`shared.txt` with the lines of the first `lowers` lower pull requests."""
    return 'shared.txt at the base\n' + ''.join(line.format(n) for n in range(lowers) for line in _LINES)


def _world(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    closes: bool = True,
    entry: bool = False,
    lowers: int = 0,
    upper: str = UPPER,
    opener: str = BUILDER,
) -> World:
    """A remote whose `main` moved after the builder pushed its branch, and a claimed, reviewable pull request.

    `opener` is what the front matter of the dispatch that opened it says of its role and the pull request.

    With `entry`, the builder's work also adds `ENTRY`'s line to `shared.txt`.
    With `lowers`, it is stacked on that many pull requests, each of two
    commits that add a line to `shared.txt`, as the work does after them with
    the line `upper`.
    """
    remote, checkout = repositories(tmp_path, monkeypatch)

    # The builder's workspace, its work, and its push, as AGENTS.md has them.
    _ = run(checkout, 'jj', 'workspace', 'add', '-r', 'main', f'.claude/workspaces/{WORKSPACE}')
    workspace = checkout / '.claude' / 'workspaces' / WORKSPACE
    under: list[str] = []
    for lower in range(lowers):
        for text in (_shared(lower) + _LINES[0].format(lower), _shared(lower + 1)):
            _ = (workspace / 'shared.txt').write_text(text)
            _ = run(workspace, 'jj', 'describe', '-m', f'the change under it, {lower}')
            _ = run(workspace, 'jj', 'new')
        under.append(run(workspace, 'jj', 'log', '-r', '@-', '--no-graph', '-T', 'commit_id').strip())
    _ = (workspace / 'work.txt').write_text('the work\n')
    if lowers:
        _ = (workspace / 'shared.txt').write_text(_shared(lowers) + upper)
    if entry:
        _ = (workspace / 'shared.txt').write_text(ENTRY)
    _ = run(workspace, 'jj', 'describe', '-m', 'the work')
    _ = run(workspace, 'jj', 'new')
    _ = run(workspace, 'jj', 'bookmark', 'set', BRANCH, '-r', '@-')
    _ = run(workspace, 'jj', 'git', 'push', '--bookmark', BRANCH)
    reported = run(workspace, 'jj', 'log', '-r', BRANCH, '--no-graph', '-T', 'commit_id').strip()
    _ = remote.commit('main', 'base.txt', 'base.txt once main moved\n')

    forge = RemoteForge(remote=remote, reported_head=reported)
    forge.milestones_[PARALLEL] = Milestone(PARALLEL, open=True, description='Beside the mainline.')
    forge.add(ISSUE, PARALLEL, 'area/ops', 'kind/task')
    forge.add(OTHER, PARALLEL, 'area/ops', 'kind/task')
    front = f'issue: {ISSUE}\ndone: The merge lands.\nworkspace: {WORKSPACE}\n'
    built = _brief(
        tmp_path,
        f'---\n{front}{opener}\nowned: [work.txt]\ncloses: {str(closes).lower()}\n---\n',
    )
    _ = claim.claim(forge, claim.Dispatch(built, SESSION), ISSUE, frozenset({'AGENTS.md'}))
    line = (
        f'Closes Aetf/kluster-ops#{ISSUE}, closes Aetf/kluster-ops#{OTHER}'
        if closes
        else f'Refs Aetf/kluster-ops#{ISSUE}'
    )
    forge.requests[PULL] = PullRequest(PULL, 'dispatch: the merge', BODY.format(line=line), 'OPEN', BRANCH, '', '', ())
    reviewing = _brief(tmp_path, f'---\n{front}role: review\nowned: []\npr: {PULL}\n---\n')
    _ = claim.claim(forge, claim.Dispatch(reviewing, SESSION), ISSUE, frozenset({'AGENTS.md'}))
    built = Products(tmp_path / 'dispatch')
    return World(remote, checkout, forge, reported, built, under)


def _land_lower(
    world: World, lower: int, text: str | None = None, *, merged: str = 'f' * 40, mine: bool = True, said: str = ''
) -> None:
    """The lower pull request merged as one commit of the forge's own, reviewed at the head the work is built on.

    `text` is what it left in `shared.txt`, its own change by default, and
    `merged` the head it merged at. With `mine` False, another account wrote
    the comment that names the head. `said` is the review's text in place of
    one that read that head.
    """
    base = world.remote.ref('main')
    tip = world.remote.commit('main', 'shared.txt', _shared(lower + 1) if text is None else text)
    number = LOWERS[lower]
    body = said or f'## Review — head {world.lowers[lower][:12]}\n\n**Verdict: approve.**'
    review = Comment(body, mine=mine)
    world.forge.requests[number] = PullRequest(number, 'the lower', '', 'MERGED', 'gone', merged, base, (review,))
    world.forge.landings[number] = Landing(base=base, tip=tip)


def _restack(world: World) -> None:
    """The work's own commit rebased onto the forge's `main` here, and not pushed."""
    _ = run(world.checkout, 'jj', 'git', 'fetch')
    _ = run(world.checkout, 'jj', 'rebase', '-s', BRANCH, '-d', 'main@origin')


def _one_lower(world: World) -> None:
    _land_lower(world, 0)


def _one_lower_then_restacked(world: World) -> None:
    _land_lower(world, 0)
    _restack(world)


def _one_lower_rebased_with_the_work_on_it(world: World) -> None:
    """The dispatcher's rebase of the lower pull request, before it merged, carried the work along."""
    _ = run(world.checkout, 'jj', 'git', 'fetch')
    _ = run(world.checkout, 'jj', 'rebase', '-b', BRANCH, '-d', 'main@origin')
    _land_lower(world, 0, merged=world.head(f'{BRANCH}-'))


def _resolved_here(world: World) -> None:
    """The lower pull request rebased and its conflict resolved in this checkout's store, which carried the work along.

    `main` has a line where the lower one adds its own, so both its commits conflict.
    """
    first = _shared(0) + 'a line main has first\n'
    _ = world.remote.commit('main', 'shared.txt', first)
    _ = run(world.checkout, 'jj', 'git', 'fetch')
    _ = run(world.checkout, 'jj', 'rebase', '-b', BRANCH, '-d', 'main@origin')
    resolved = first
    for above, line in ((f'{BRANCH}--', _LINES[0]), (f'{BRANCH}-', _LINES[1])):
        resolved += line.format(0)
        _ = run(world.checkout, 'jj', 'new', above)
        _ = (world.checkout / 'shared.txt').write_text(resolved)
        _ = run(world.checkout, 'jj', 'squash', '-u')
    _ = run(world.checkout, 'jj', 'new', 'main@origin')
    _land_lower(world, 0, resolved, merged=world.head(f'{BRANCH}-'))


def _resolved_here_and_pushed_then_restacked(world: World) -> None:
    """The work was pushed as the lower one's rebase carried it, and holds its own commit alone here since."""
    _resolved_here(world)
    _ = run(world.checkout, 'jj', 'git', 'push', '--bookmark', BRANCH)
    _restack(world)


def _both_rebased_and_pushed_before_the_lower_one_was_rebased_again(world: World) -> None:
    """The work was pushed on a `main` older than the one the lower pull request's last rebase carried it onto."""
    _ = run(world.checkout, 'jj', 'git', 'fetch')
    _ = run(world.checkout, 'jj', 'rebase', '-b', BRANCH, '-d', 'main@origin')
    _ = run(world.checkout, 'jj', 'git', 'push', '--bookmark', BRANCH)
    _ = world.remote.commit('main', 'between.txt', 'landed before the lower one\n')
    _one_lower_rebased_with_the_work_on_it(world)
    _ = run(world.checkout, 'jj', 'git', 'fetch')


def _two_lowers(world: World) -> None:
    _land_lower(world, 0)
    _ = world.remote.commit('main', 'between.txt', 'landed between the two\n')
    _land_lower(world, 1)


@pytest.mark.parametrize(
    ('lowers', 'arrange'),
    [
        (1, _one_lower),
        (1, _one_lower_then_restacked),
        (1, _one_lower_rebased_with_the_work_on_it),
        (1, _resolved_here),
        (1, _resolved_here_and_pushed_then_restacked),
        (1, _both_rebased_and_pushed_before_the_lower_one_was_rebased_again),
        (2, _two_lowers),
    ],
)
def test_a_stacked_pull_request_lands_by_its_own_commits_once_the_one_under_it_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lowers: int, arrange: Callable[[World], None]
) -> None:
    """The first merge pushes the rebase and stops on a red check, so the second compares the pushed head as well."""
    world = _world(tmp_path, monkeypatch, lowers=lowers)
    world.review(world.reported)
    arrange(world)
    under = world.remote.ref('main')
    world.forge.reports = [[Check('checks', Bucket.FAIL), Check('changes', Bucket.PASS)], PASSED]

    with pytest.raises(Stopped, match='required checks'):
        _ = world.merge()
    assert world.remote.ref(BRANCH) != world.reported
    _ = world.merge()

    world.landed()
    # The work alone landed: one commit, which adds its two lines.
    assert run(world.remote.bare, 'git', 'rev-list', f'{under}..main').split() == [world.remote.ref('main')]
    changed = run(world.remote.bare, 'git', 'diff', '--unified=0', under, 'main')
    lines = [line for line in changed.splitlines() if line[0] in '+-' and line[:3] not in ('+++', '---')]
    assert lines == [f'+{UPPER.strip()}', '+the work']


@pytest.mark.parametrize('pushed', [False, True], ids=['here', 'on-the-forge'])
def test_a_stacked_pull_request_whose_own_change_moved_is_not_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pushed: bool
) -> None:
    world = _world(tmp_path, monkeypatch, lowers=1)
    world.review(world.reported)
    _one_lower_then_restacked(world)
    if pushed:
        _ = run(world.checkout, 'jj', 'git', 'push', '--bookmark', BRANCH)
        # The indentation alone, which `git patch-id` ignores.
        _ = world.remote.commit(BRANCH, 'work.txt', '    the work\n')
        _ = run(world.checkout, 'jj', 'git', 'fetch')
    else:
        _ = run(world.checkout, 'jj', 'new', BRANCH)
        _ = (world.checkout / 'work.txt').write_text('    the work\n')
        _ = run(world.checkout, 'jj', 'squash', '-u')

    if pushed:
        with pytest.raises(Refused) as refused:
            _ = world.merge()
        assert [r.precondition for r in refused.value.refusals] == [Precondition.HEAD]
    else:
        with pytest.raises(Stopped, match='holds another change'):
            _ = world.merge()

    world.unmerged()


def _named_by_another_account(world: World) -> None:
    _land_lower(world, 0, mine=False)


def _merged_without_its_second_line(world: World) -> None:
    """The lower pull request dropped a line after the work was built on it, which the work's branch still holds."""
    _land_lower(world, 0, _shared(0) + _LINES[0].format(0))


def _second_merged_without_its_second_line(world: World) -> None:
    _land_lower(world, 0)
    _land_lower(world, 1, _shared(1) + _LINES[0].format(1))


def _merged_with_its_first_line_changed(world: World) -> None:
    """The lower pull request's first commit was amended after the work was built on it; it landed as two commits.

    Its old change conflicts with the amended commit in the one path where the two differ.
    """
    base = world.remote.ref('main')
    amended = _shared(0) + 'a line of 0, as the review had it\n'
    _ = world.remote.commit('main', 'shared.txt', amended)
    _land_lower(world, 0, amended + _LINES[1].format(0))
    landing = world.forge.landings[LOWERS[0]]
    world.forge.landings[LOWERS[0]] = replace(landing, base=base)


@pytest.mark.parametrize(
    ('lowers', 'arrange'),
    [
        # Nothing names it, so the whole branch is rebased and conflicts.
        (1, _named_by_another_account),
        (1, _merged_without_its_second_line),
        (1, _merged_with_its_first_line_changed),
        (2, _second_merged_without_its_second_line),
    ],
)
def test_a_stack_nothing_says_the_start_of_stops_with_nothing_pushed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lowers: int, arrange: Callable[[World], None]
) -> None:
    # The work leaves `shared.txt` alone, so its own commit would land with no conflict.
    world = _world(tmp_path, monkeypatch, lowers=lowers, upper='')
    world.review(world.reported)
    arrange(world)

    with pytest.raises(Stopped):
        _ = world.merge()

    assert world.remote.ref(BRANCH) == world.reported
    world.unmerged()


def test_a_restack_pushed_over_a_lower_change_that_moved_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, lowers=1)
    world.review(world.reported)
    _merged_without_its_second_line(world)
    _restack(world)
    _ = run(world.checkout, 'jj', 'new', BRANCH)
    _ = (world.checkout / 'shared.txt').write_text(_shared(0) + _LINES[0].format(0) + UPPER)
    _ = run(world.checkout, 'jj', 'squash', '-u')
    _ = run(world.checkout, 'jj', 'git', 'push', '--bookmark', BRANCH)

    with pytest.raises(Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [Precondition.HEAD]
    world.unmerged()


def test_a_lower_commit_amended_in_the_upper_branch_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lower pull request has merged, so what was put into its commit here would be dropped unsaid."""
    world = _world(tmp_path, monkeypatch, lowers=1)
    world.review(world.reported)
    _land_lower(world, 0)
    _ = run(world.checkout, 'jj', 'git', 'fetch')
    _built_below(world, 'squash', '--into', f'{BRANCH}-', '-u', path='later.txt', text='unreported\n')

    with pytest.raises(Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [Precondition.HEAD]
    world.unmerged()


def test_a_commit_the_review_of_another_pull_request_cites_is_the_branchs_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The branch's three commits are its own, and `main` conflicts with the first two where the other one landed.

    Taken as the head that review read, the cited commit would be where the
    branch's own commits begin, and the two would never land.
    """
    world = _world(tmp_path, monkeypatch, lowers=1, upper='')
    world.review(world.reported)
    first = _shared(0) + 'a line main has first\n'
    _ = world.remote.commit('main', 'shared.txt', first)
    cites = f'`shared.txt:2` will collide with the open branch at `{world.lowers[0][:12]}`.'
    said = f'## Review — head {"e" * 40}\n\n1. {cites}\n\n**Verdict: approve.**'
    _land_lower(world, 0, first + 'what the other one is about\n', merged='e' * 40, said=said)

    with pytest.raises(Stopped) as stopped:
        _ = world.merge()

    assert stopped.type is Stopped
    assert world.remote.ref(BRANCH) == world.reported
    world.unmerged()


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
    world.review(world.reported)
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

    class Refusing(Products):
        def remove(self, workspace: str) -> None:
            raise NotRemoved(f'{self.of(workspace)} is left')

    world = _world(tmp_path, monkeypatch)
    directory = _build(world, WORKSPACE)
    world.built = Refusing(world.built.root)
    world.review(world.reported)

    _ = world.merge()

    world.landed()
    assert f'{directory} is left' in caplog.text


@pytest.mark.parametrize('name', ['', '.', '..', 'a/b', '../outside', '/absolute'])
def test_a_name_that_is_not_one_path_segment_names_no_directory(name: str) -> None:
    with pytest.raises(NameRefused):
        _ = Products(Path('/root-of-the-case')).of(name)


@pytest.mark.parametrize(('closes', 'remains'), [(True, None), (False, 'the live drill')], ids=['closes', 'refs'])
def test_a_reviewed_reported_unmoved_head_merges_and_its_dispatch_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool, remains: str | None
) -> None:
    world = _world(tmp_path, monkeypatch, closes=closes)
    world.review(world.reported)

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
    world.review(world.reported)
    world.forge.fail = {'relabel'}

    with pytest.raises(Stopped, match='close-out stopped'):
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
    world.review(world.reported)
    world.forge.fail = {failing}

    with pytest.raises(Stopped, match='close-out stopped'):
        _ = world.merge(remains='the rest')
    assert world.forge.issue(ISSUE).open
    _ = world.merge()

    world.landed()
    assert world.forge.issue(ISSUE).open
    assert [c.body for c in world.forge.comments(ISSUE) if 'What remains:' in c.body] == [
        f'{world.forge.requests[PULL].url} merged, and leaves this issue open. What remains: the rest'
    ]


def test_a_close_out_told_what_remains_says_that_and_not_what_the_ready_record_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, closes=False)
    world.forge.comment(ISSUE, ready.Ready(SESSION, PULL, world.reported, remains='all of it').render())
    world.forge.requests[PULL] = replace(world.forge.pull_request(PULL), state='MERGED')

    _ = world.merge(remains='the rest')

    [said] = [c.body for c in world.forge.comments(ISSUE) if 'What remains:' in c.body]
    assert said.endswith('What remains: the rest')


def test_a_pull_request_merged_by_hand_is_closed_out_on_what_its_holder_says_remains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No ready record stands, so nothing but the command line says what remains."""
    world = _world(tmp_path, monkeypatch, closes=False)
    world.forge.requests[PULL] = replace(world.forge.pull_request(PULL), state='MERGED')

    with pytest.raises(Refused) as refused:
        _ = world.merge()
    assert [r.precondition for r in refused.value.refusals] == [Precondition.REMAINS]
    _ = world.merge(remains='the rest')

    assert not world.dispatches()


def test_a_rerun_leaves_open_the_issue_whatever_a_design_claimed_since_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The later design names the merged pull request, is live, and is briefed to close the issue."""
    world = _world(tmp_path, monkeypatch, closes=False, opener=DESIGN_BY_NUMBER)
    world.review(world.reported)
    _ = world.merge(remains='the rest')
    front = (
        f'issue: {ISSUE}\ndone: It lands.\nworkspace: tl-later\n{DESIGN_BY_NUMBER}\nowned: [other.txt]\ncloses: true\n'
    )
    later = _brief(tmp_path, f'---\n{front}---\n')
    _ = claim.claim(world.forge, claim.Dispatch(later, SESSION), ISSUE, frozenset({'AGENTS.md'}))

    _ = world.merge(remains='the rest')

    assert world.forge.issue(ISSUE).open


@pytest.mark.parametrize('failing', ['end-record', 'relabel'], ids=['before-the-end', 'after-the-end'])
def test_the_session_that_merged_finishes_its_close_out_beside_another_sessions_abandoned_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    world = _world(tmp_path, monkeypatch, opener=DESIGN_BY_NUMBER)
    _abandoned_beside(world, 'session-of-another-dispatcher')
    world.review(world.reported)
    world.forge.fail = {failing}

    with pytest.raises(Stopped, match='close-out stopped'):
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
        world.forge.comment(ISSUE, ready.Ready(SESSION, PULL, world.reported).render())
    world.forge.requests[PULL] = replace(world.forge.requests[PULL], state='MERGED')

    with pytest.raises(Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [Precondition.NOT_HELD]
    assert world.dispatches()


def _moved(world: World) -> None:
    _ = world.remote.commit(BRANCH, 'work.txt', 'the work, as someone else pushed it\n')
    world.review(world.reported)


def _moved_and_fetched(text: str) -> Callable[[World], None]:
    """Someone else's push of `text` over the reviewed work, which the dispatcher's routine fetch brought in."""

    def arrange(world: World) -> None:
        _ = world.remote.commit(BRANCH, 'work.txt', text)
        _ = run(world.checkout, 'jj', 'git', 'fetch')
        world.review(world.reported)

    return arrange


def _reported_out_of_the_store(world: World) -> None:
    world.reported = 'ab' * 20
    world.review(world.reported)


def _built_below(world: World, *command: str, path: str, text: str) -> None:
    """The builder's next push: `text` at `path`, committed with the `jj` command given, under the reviewed work."""
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    _ = (workspace / path).write_text(text)
    _ = run(workspace, 'jj', *command)
    _ = run(workspace, 'jj', 'git', 'push', '--bookmark', BRANCH)


def _a_commit_put_under(world: World) -> None:
    world.review(world.reported)
    _built_below(world, 'squash', '-B', BRANCH, '-m', 'under it', path='later.txt', text='unreported\n')


def _its_first_commit_amended(world: World) -> None:
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    _ = (workspace / 'second.txt').write_text('the second commit of the work\n')
    _ = run(workspace, 'jj', 'commit', '-m', 'the second commit')
    _ = run(workspace, 'jj', 'bookmark', 'set', BRANCH, '-r', '@-')
    _ = run(workspace, 'jj', 'git', 'push', '--bookmark', BRANCH)
    world.reported = world.head()
    world.review(world.reported)
    _built_below(world, 'squash', '--into', f'{BRANCH}-', '-u', path='later.txt', text='unreported\n')


def _a_draft(world: World) -> None:
    world.review(world.reported)
    world.forge.requests[PULL] = replace(world.forge.requests[PULL], draft=True)


def _into_another_branch(world: World) -> None:
    world.review(world.reported)
    world.forge.requests[PULL] = replace(world.forge.requests[PULL], into=SIBLING_BRANCH)


def _reviewed_earlier(world: World) -> None:
    # The review read the round before the builder's latest report.
    world.review('0123456789ab' + world.reported[12:])


def _moved_under_a_colon_heading(world: World) -> None:
    # A review headed `Review:` names the head, so only the moved head is refused.
    _ = world.remote.commit(BRANCH, 'work.txt', 'the work, as someone else pushed it\n')
    world.review(world.reported, '## Review: style angle')


def _reviewed_under_another_heading(world: World) -> None:
    # A heading that only opens with the word is no review's.
    world.review(world.reported, '## Review answers')


def _closing_under_records_that_do_not_read(world: World) -> None:
    # The description closes #918 too, which is claimed and whose record has no block to read.
    world.forge.relabel(OTHER, add=[ledger.CLAIMED])
    world.forge.comment(OTHER, f'{record.HEADING}\n\nA record with no block.')
    world.review(world.reported)


def _closing_beside_a_sibling(world: World) -> None:
    # The merge would close the issue another slice is still building under.
    _ = world.sibling()
    world.review(world.reported)


@pytest.mark.parametrize(
    ('arrange', 'precondition'),
    [
        (_moved, Precondition.HEAD),
        # The same change to `git patch-id`, which ignores whitespace: a
        # space taken out, and the line indented, which in Python moves a
        # statement into or out of a block.
        (_moved_and_fetched('thework\n'), Precondition.HEAD),
        (_moved_and_fetched('    the work\n'), Precondition.HEAD),
        (_a_commit_put_under, Precondition.HEAD),
        (_its_first_commit_amended, Precondition.HEAD),
        (_a_draft, Precondition.CLOSED),
        (_into_another_branch, Precondition.CLOSED),
        (_reviewed_earlier, Precondition.REVIEW),
        (_moved_under_a_colon_heading, Precondition.HEAD),
        (_reviewed_under_another_heading, Precondition.REVIEW),
        (_reported_out_of_the_store, Precondition.HEAD),
        (_closing_beside_a_sibling, Precondition.OTHERS_LIVE),
        (_closing_under_records_that_do_not_read, Precondition.RECORD_UNREADABLE),
    ],
    ids=[
        'moved-head',
        'moved-head-without-a-space',
        'moved-head-indented',
        'a-commit-put-under',
        'its-first-commit-amended',
        'a-draft',
        'into-another-branch',
        'unreviewed-head',
        'moved-head-under-a-colon-review',
        'review-answers-is-no-review',
        'reported-head-out-of-the-store',
        'closes-beside-another',
        'closes-unreadable',
    ],
)
def test_a_merge_is_refused_before_it_changes_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arrange: Callable[[World], None], precondition: Precondition
) -> None:
    world = _world(tmp_path, monkeypatch)
    arrange(world)
    branch, main = world.remote.ref(BRANCH), world.remote.ref('main')
    local = run(world.checkout, 'jj', 'log', '-r', BRANCH, '--no-graph', '-T', 'commit_id')

    with pytest.raises(Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [precondition]
    assert (world.remote.ref(BRANCH), world.remote.ref('main')) == (branch, main)
    assert run(world.checkout, 'jj', 'log', '-r', BRANCH, '--no-graph', '-T', 'commit_id') == local
    assert world.forge.requests[PULL].state == 'OPEN'
    assert world.dispatches()


def _claim_other(world: World) -> None:
    """A builder dispatch on #918, which the description closes beside the dispatch's own issue."""
    front = f'issue: {OTHER}\nrole: builder\ndone: Its work lands.\nowned: [other.txt]\ncloses: true\n'
    other = _brief(world.checkout.parent, f'---\n{front}workspace: b-918\nbranch: b-918-work\n---\n')
    _ = claim.claim(world.forge, claim.Dispatch(other, SESSION), OTHER, frozenset({'AGENTS.md'}))


def test_the_close_out_of_a_merged_pull_request_leaves_another_issue_open_under_its_live_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Merged outside `dispatch merge`, its keywords not fired: the close-out closes its own issue and not #918."""
    world = _world(tmp_path, monkeypatch)
    _claim_other(world)
    world.forge.requests[PULL] = replace(world.forge.requests[PULL], state='MERGED')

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
    world.review(world.reported)
    main = world.remote.ref('main')

    with pytest.raises(Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [Precondition.OTHERS_LIVE]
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
    world.review(world.reported)

    _ = world.merge(remains='the other slices')

    assert [d.name.workspace for d in world.dispatches()] == [SIBLING]
    assert ledger.CLAIMED in world.forge.issue(ISSUE).labels
    assert WORKSPACE not in _workspaces(world) and SIBLING in _workspaces(world)
    assert (world.checkout / '.claude' / 'workspaces' / SIBLING).is_dir()
    assert built.is_dir()
    # Every reader of the ledger still holds the other slice live: the claim
    # amends it, the hooks pass its spawn, report and pull request, the gates
    # find its dispatch, and the audit finds its workspace named.
    assert not claim.check(world.forge, claim.Dispatch(sibling, SESSION), ISSUE, frozenset({'AGENTS.md'})).refusals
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
    _ = claim.claim(world.forge, claim.Dispatch(beside, SESSION), ISSUE, frozenset({'AGENTS.md'}))
    return beside


def test_a_merge_leaves_a_workspace_a_live_dispatch_still_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two dispatches share a workspace on different branches, and one merges."""
    world = _world(tmp_path, monkeypatch, closes=False)
    _ = _claim_beside(world, WORKSPACE, 'b-917-other', closes=False)
    built = _build(world, WORKSPACE)
    world.review(world.reported)

    _ = world.merge(remains='the other branch')

    assert [d.name.branch for d in world.dispatches()] == ['b-917-other']
    assert WORKSPACE in _workspaces(world)
    assert built.is_dir()


def _unreadable_record(world: World) -> None:
    world.forge.comment(ISSUE, f'{record.HEADING}\n\nA record with no block.')


@pytest.mark.parametrize(
    ('lowers', 'lands'),
    [(0, World.sibling), (0, _claim_other), (0, _unreadable_record), (1, World.sibling)],
    ids=[
        'a-dispatch-on-its-issue',
        'a-dispatch-on-another-issue-it-closes',
        'a-record-that-does-not-read',
        'a-dispatch-on-its-issue-the-branch-stacked',
    ],
)
def test_what_lands_in_the_wait_on_an_issue_the_merge_closes_stops_it_with_nothing_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lowers: int, lands: Callable[[World], object]
) -> None:
    world = _world(tmp_path, monkeypatch, lowers=lowers)
    world.forge.keywords = True
    world.review(world.reported)
    if lowers:
        _one_lower(world)
    world.forge.in_wait = lambda: lands(world)

    with pytest.raises(Stopped):
        _ = world.merge()

    assert world.remote.ref(BRANCH) != world.reported
    assert world.forge.merges == 0
    assert world.forge.requests[PULL].state == 'OPEN'
    assert world.forge.issue(ISSUE).open and world.forge.issue(OTHER).open


@pytest.mark.parametrize('lowers', [0, 1], ids=['on-main', 'stacked'])
def test_a_dispatch_claimed_as_main_moves_under_the_merge_stops_the_next_round(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lowers: int
) -> None:
    """The first merge request finds `main` moved, and the next round waits on CI again."""
    world = _world(tmp_path, monkeypatch, lowers=lowers)
    world.review(world.reported)
    if lowers:
        _one_lower(world)

    def moves_and_claims() -> None:
        _ = world.remote.commit('main', 'between.txt', 'another merge\n')
        _ = world.sibling()

    world.forge.before_merge = moves_and_claims

    with pytest.raises(Stopped):
        _ = world.merge()

    assert world.forge.merges == 1
    # The second round pushed the work onto the `main` that moved.
    assert run(world.remote.bare, 'git', 'merge-base', BRANCH, 'main').strip() == world.remote.ref('main')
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
    world.review(world.reported)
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
    world.review(world.reported)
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
    world.review(world.reported)
    angle = _second_angle(world)
    world.forge.after_end = lambda: _claim_past_its_check(world, angle)

    _ = world.merge()

    assert not world.forge.issue(ISSUE).open


def test_a_review_of_the_pull_request_claimed_while_the_merge_runs_ends_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    angle = _second_angle(world)
    world.forge.in_wait = lambda: claim.claim(
        world.forge, claim.Dispatch(angle, SESSION), ISSUE, frozenset({'AGENTS.md'})
    )

    _ = world.merge()

    world.landed()


@pytest.mark.parametrize('late', [False, True], ids=['as-it-merges', 'after-the-end-record'])
def test_a_record_posted_while_the_merge_runs_that_does_not_read_stops_the_close_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    """Nothing says what is live, so the label and the workspace stay; once it is taken away, a second merge ends it."""
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)

    if late:
        world.forge.after_end = lambda: _unreadable_record(world)
    else:
        world.forge.before_merge = lambda: _unreadable_record(world)

    with pytest.raises(Stopped, match='close-out stopped'):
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
    world.review(world.reported)

    _ = world.merge()

    world.landed()


def test_a_record_that_leaves_its_issue_open_needs_what_remains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, closes=False)
    world.review(world.reported)

    with pytest.raises(Refused) as refused:
        _ = world.merge()

    assert [r.precondition for r in refused.value.refusals] == [Precondition.REMAINS]


def test_a_rebase_that_conflicts_stops_with_nothing_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    _ = world.remote.commit('main', 'work.txt', 'main has a work.txt of its own\n')
    branch = world.remote.ref(BRANCH)

    with pytest.raises(Stopped, match='conflicts with main'):
        _ = world.merge()

    assert world.remote.ref(BRANCH) == branch
    world.unmerged()


def test_a_red_check_run_again_lands_on_a_second_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The first run pushes its rebase and stops on the red check, so the
    # forge's head is the dispatcher's own rebase of the reported head, which
    # the review did not name. The check passes on a re-run of its job, and
    # the second run lands it.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.reports = [[Check('checks', Bucket.FAIL), Check('changes', Bucket.PASS)]]

    with pytest.raises(Stopped, match='checks fail'):
        _ = world.merge()
    world.unmerged()
    assert world.remote.ref(BRANCH) != world.reported

    world.forge.reports = [PASSED]
    _ = world.merge()

    world.landed()


def test_a_rebase_whose_hunk_main_already_carries_lands_on_a_second_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another pull request lands the same line on `main` first, so the
    # rebase carries one hunk fewer than the reported change; then a check
    # fails and passes on a re-run of its job.
    world = _world(tmp_path, monkeypatch, entry=True)
    world.review(world.reported)
    _ = world.remote.commit('main', 'shared.txt', ENTRY)
    world.forge.reports = [[Check('checks', Bucket.FAIL), Check('changes', Bucket.PASS)]]

    with pytest.raises(Stopped, match='checks fail'):
        _ = world.merge()
    world.forge.reports = [PASSED]
    _ = world.merge()

    world.landed()
    assert run(world.remote.bare, 'git', 'show', f'{world.remote.ref("main")}:shared.txt') == ENTRY


def test_a_push_that_failed_is_taken_up_by_a_second_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The bookmark here is the rebase, and the forge still holds the reported head.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)

    with pytest.raises(Stopped, match='takes it up again'):
        _ = world.merge(repository=FailingPush(world.checkout))
    assert world.remote.ref(BRANCH) == world.reported
    assert world.head() != world.reported

    _ = world.merge()

    world.landed()


@pytest.mark.parametrize(
    ('path', 'text'),
    [('later.txt', 'unreported\n'), ('work.txt', 'the\twork\n')],
    ids=['a-new-file', 'whitespace-only'],
)
def test_a_bookmark_holding_unreported_work_is_not_pushed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, text: str
) -> None:
    # The builder's later commit, set on the bookmark here and never pushed.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    _ = (workspace / path).write_text(text)
    _ = run(workspace, 'jj', 'describe', '-m', 'later')
    _ = run(workspace, 'jj', 'new')
    _ = run(workspace, 'jj', 'bookmark', 'set', BRANCH, '-r', '@-')

    with pytest.raises(Stopped, match='holds another change'):
        _ = world.merge()

    assert world.remote.ref(BRANCH) == world.reported
    world.unmerged()


def test_a_fold_of_the_reported_head_lands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The builder's second round is a commit of its own, reported and
    # reviewed; the dispatcher folds the two here before the merge.
    world = _world(tmp_path, monkeypatch)
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    _ = (workspace / 'work.txt').write_text('the work\n')
    _ = (workspace / 'review.txt').write_text('the fix round\n')
    _ = run(workspace, 'jj', 'describe', '-m', 'the fix round')
    _ = run(workspace, 'jj', 'new')
    _ = run(workspace, 'jj', 'bookmark', 'set', BRANCH, '-r', '@-')
    _ = run(workspace, 'jj', 'git', 'push', '--bookmark', BRANCH)
    world.reported = world.head()
    world.review(world.reported)
    _ = run(world.checkout, 'jj', 'squash', '--from', BRANCH, '--into', f'{BRANCH}-', '-m', 'the work')
    assert world.head() != world.reported

    _ = world.merge()

    world.landed()
    main = world.remote.ref('main')
    assert run(world.remote.bare, 'git', 'show', f'{main}:review.txt') == 'the fix round\n'
    assert run(world.remote.bare, 'git', 'rev-list', '--count', f'{main}^..{main}') == '1\n'


def test_a_red_required_check_stops_with_nothing_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.reports = [[Check('checks', Bucket.FAIL), Check('changes', Bucket.PASS)]]

    with pytest.raises(Stopped, match='checks fail'):
        _ = world.merge()

    world.unmerged()


def test_main_moving_under_the_merge_goes_round_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)

    def another_merge() -> None:
        _ = world.remote.commit('main', 'shared.txt', 'another merge\n')

    world.forge.before_merge = another_merge

    _ = world.merge()

    world.landed()
    assert world.forge.merges == 2


def test_a_forge_error_on_a_later_round_is_a_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The first round pushed, and `main` moved under its merge; the second
    # round's fetch fails before it pushes anything of its own.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)

    def another_merge() -> None:
        _ = world.remote.commit('main', 'shared.txt', 'another merge\n')

    world.forge.before_merge = another_merge

    with pytest.raises(Stopped, match='takes it up again'):
        _ = world.merge(repository=FailingSecondFetch(world.checkout))

    world.unmerged()


def test_a_check_reported_late_is_waited_for_before_main_is_asked_to_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `checks` is reported once every job it needs has ended, after `changes`
    # and the previews have passed.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.reports = [[Check('changes', Bucket.PASS)], PASSED]

    _ = world.merge()

    world.landed()
    assert world.forge.merges == 1


def test_a_merge_refused_for_anything_else_stops_with_the_forges_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.blocked = True

    with pytest.raises(Stopped, match='Branch is protected'):
        _ = world.merge()

    assert world.forge.merges == 1
    world.unmerged()


def test_a_failed_read_in_a_wait_is_read_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.fail = {'checks-read'}

    _ = world.merge()

    world.landed()


@pytest.mark.parametrize(
    ('closes', 'failing'), [(True, 'relabel'), (False, 'end-record')], ids=['after-the-end', 'before-the-end']
)
def test_a_close_out_that_stopped_is_finished_by_merging_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, closes: bool, failing: str
) -> None:
    world = _world(tmp_path, monkeypatch, closes=closes)
    world.review(world.reported)
    world.forge.fail = {failing}
    remains = None if closes else 'the live drill'

    with pytest.raises(Stopped, match='close-out stopped'):
        _ = world.merge(remains=remains)
    assert world.forge.requests[PULL].state == 'MERGED'
    _ = world.merge(remains=remains)

    world.landed()
    bodies = [c.body for c in world.forge.comments(ISSUE)]
    assert sum(body.startswith(record.HEADING) and '"event": "end"' in body for body in bodies) == 1
    assert sum('What remains:' in body for body in bodies) == (0 if closes else 1)
    assert len(world.forge.closed) == (2 if closes else 0)


RED_PREVIEW = Check('preview (k8s-base)', Bucket.FAIL, RUN)


@pytest.mark.parametrize('bucket', [Bucket.FAIL, Bucket.CANCEL])
def test_a_red_stack_preview_stops_naming_it_with_nothing_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bucket: Bucket
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.previews = [[*PREVIEWED, replace(RED_PREVIEW, bucket=bucket)]]

    with pytest.raises(Stopped) as stopped:
        _ = world.merge()

    assert RED_PREVIEW.name in str(stopped.value) and RUN in str(stopped.value)
    assert world.forge.merges == 0
    world.unmerged()


def test_the_previews_are_read_at_the_head_the_merge_pushed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The reported head's previews passed; the rebase onto the `main` that
    # moved breaks one.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.stale = PREVIEWED
    world.forge.previews = [[RED_PREVIEW]]

    with pytest.raises(Stopped, match=re.escape(RED_PREVIEW.name)):
        _ = world.merge()

    assert world.forge.merges == 0
    world.unmerged()


@pytest.mark.parametrize(
    'before',
    [[], [replace(RED_PREVIEW, bucket=Bucket.PENDING)]],
    ids=['unreported', 'pending'],
)
def test_a_preview_not_finished_is_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: list[Check]
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.previews = [before, before, [RED_PREVIEW]]

    with pytest.raises(Stopped, match=re.escape(RED_PREVIEW.name)):
        _ = world.merge()

    assert world.forge.merges == 0
    world.unmerged()


def test_a_skipped_preview_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A change that touches no stack: the matrix stands down, and reports one skipped `preview`.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.previews = [[Check('preview', Bucket.SKIPPING, RUN)]]

    _ = world.merge()

    world.landed()


def _ends(world: World) -> list[record.Record]:
    """The `end` records on the dispatch's issue."""
    parsed = [record.parse(ISSUE, c) for c in world.forge.comments(ISSUE)]
    return [r for r in parsed if r is not None and r.event is record.Event.END]


def test_a_red_preview_merges_on_the_operators_word_naming_it_which_the_end_record_quotes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.previews = [[*PREVIEWED, RED_PREVIEW]]
    word = 'The k8s-base preview is red on the provider outage; merge it.'

    _ = world.merge(word=word, past=[RED_PREVIEW.name])

    world.landed()
    [ended] = _ends(world)
    assert ended.waiver is not None and ended.waiver.quote == word
    [passed] = ended.waiver.passed
    assert RED_PREVIEW.name in passed and RUN in passed


def test_a_word_naming_another_preview_stops_naming_the_red_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The word is about one stack's outage; the rebase broke another stack.
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.previews = [[RED_PREVIEW]]

    with pytest.raises(Stopped, match=re.escape(RED_PREVIEW.name)):
        _ = world.merge(word='The dns preview is red on the Cloudflare outage; merge it.', past=['preview (dns)'])

    assert world.forge.merges == 0
    world.unmerged()


@pytest.mark.parametrize(
    ('word', 'refusal'), [('  ', claim.WordRefused), (None, PastRefused)], ids=['blank-word', 'past-without-a-word']
)
def test_a_word_that_licenses_nothing_is_refused_before_anything_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, word: str | None, refusal: type[Exception]
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.previews = [[RED_PREVIEW]]
    branch, main = world.remote.ref(BRANCH), world.remote.ref('main')

    with pytest.raises(refusal):
        _ = world.merge(word=word, past=[RED_PREVIEW.name])

    assert (world.remote.ref(BRANCH), world.remote.ref('main')) == (branch, main)
    world.unmerged()


def test_the_end_record_of_a_merge_by_hand_waits_for_the_word(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The preview is red at the head that merged, and no ready record holds a word that names it."""
    world = _world(tmp_path, monkeypatch)
    world.forge.requests[PULL] = replace(world.forge.pull_request(PULL), state='MERGED')
    world.forge.previews = [[RED_PREVIEW]]
    word = "The preview's credential is missing; merge it."

    with pytest.raises(Stopped, match=re.escape(RED_PREVIEW.name)):
        _ = world.merge()
    assert not _ends(world)
    assert world.dispatches()
    _ = world.merge(word=word, past=[RED_PREVIEW.name])

    [ended] = _ends(world)
    assert ended.waiver is not None and ended.waiver.quote == word
    [passed] = ended.waiver.passed
    assert RED_PREVIEW.name in passed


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
    repository holds none of the commits, which is told the pull request and
    its head alone. The audit names the close-out as owed until the last write.
    """
    world = _world(tmp_path, monkeypatch, closes=closes)
    world.review(world.reported)
    world.forge.keywords = keywords
    world.forge.previews = [[*PREVIEWED, RED_PREVIEW]]
    word = 'The k8s-base preview is red on the provider outage; merge it.'
    elsewhere = tmp_path / 'elsewhere'
    _ = run(tmp_path, 'jj', 'git', 'init', '--colocate', str(elsewhere))
    built = _build(world, WORKSPACE)
    made: list[str] = []

    def dies(what: str) -> None:
        if world.forge.requests[PULL].state == 'MERGED':
            made.append(what)
            raise Died

    world.forge.after_write = dies
    with pytest.raises(Died):
        _ = world.merge(remains=None if closes else 'the live drill', word=word, past=[RED_PREVIEW.name])
    again = replace(world, built=Products(tmp_path / 'dispatch-elsewhere'))
    for _ in range(20):
        found = audit.audit(world.forge, _workspaces(world), world.built)
        owed = [f for f in found if f.anomaly is audit.Anomaly.CLOSE_OUT_OWED]
        assert [f'#{PULL}' in f.about for f in owed] == ([True] if ledger.claimed(world.forge.issue(ISSUE)) else [])
        # What a dispatch has on disk is named for removal once it has ended, and not as its issue closes.
        assert any(WORKSPACE in f.about for f in found) == (not world.dispatches())
        try:
            _ = again.merge(repository=Jj(elsewhere), session=ELSEWHERE)
        except Died:
            continue
        break
    else:
        pytest.fail('no run was left with nothing to write')

    assert len(set(made)) == len(made)
    assert made[-1] == f'unlabel #{ISSUE}: {ledger.CLAIMED}'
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
    _ = world.merge()
    world.landed()
    assert not built.exists()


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
    """An edit made after the merge's rebase is in a workspace that `jj` calls stale."""
    world = _world(tmp_path, monkeypatch)
    built = _build(world, WORKSPACE)
    workspace = world.checkout / '.claude' / 'workspaces' / WORKSPACE
    world.review(world.reported)
    if not late:
        leaves(workspace)
    elif leaves is _an_edit:
        world.forge.in_wait = lambda: leaves(workspace)
    else:

        def commits() -> None:
            _ = run(workspace, 'jj', 'workspace', 'update-stale')
            leaves(workspace)

        world.forge.in_wait = commits

    _ = world.merge()

    assert not world.dispatches()
    assert WORKSPACE in _workspaces(world) and workspace.exists() and built.exists()
    assert f'left the workspace {WORKSPACE} standing' in caplog.text
    # The edit is in the repository, whichever commit holds it.
    held = run(world.checkout, 'jj', 'log', '-r', 'files("unlanded.txt")', '--no-graph', '-T', '"held\\n"')
    assert held


#: Another session's pull request, whose merge took the turn first.
AHEAD = 4900


def _behind_another_merge(world: World) -> None:
    """The repository has the turn's label, and another merge holds the turn."""
    _ = run(world.remote.bare, 'git', 'branch', 'ahead', 'main')
    world.forge.requests[AHEAD] = PullRequest(AHEAD, 'the merge ahead', '', 'OPEN', 'ahead', '', '', ())
    world.forge.label_pull(AHEAD, turn.LABEL)


def _merge_ahead(world: World) -> None:
    """The merge ahead lands, and the forge moves `main`."""
    _ = world.remote.commit('main', 'ahead.txt', 'landed ahead\n')
    world.forge.requests[AHEAD] = replace(world.forge.requests[AHEAD], state='MERGED')


def test_a_merge_behind_another_leaves_its_branch_alone_until_that_one_lands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    _behind_another_merge(world)
    fetched = world.head('main@origin')
    waiting: list[tuple[str, str, str]] = []

    def lands() -> None:
        waiting.append((world.head('main@origin'), world.head(), world.remote.ref(BRANCH)))
        _merge_ahead(world)

    _ = world.merge(clock=Clock(in_pause=lands))

    assert waiting == [(fetched, world.reported, world.reported)]
    world.landed()
    # One round: the `main` it was rebased onto already held the merge ahead.
    assert world.forge.merges == 1


def test_a_precondition_that_broke_in_the_wait_for_the_turn_is_refused_when_it_comes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    _behind_another_merge(world)

    def claims_and_lands() -> None:
        _ = world.sibling()
        _merge_ahead(world)

    with pytest.raises(Refused) as refused:
        _ = world.merge(clock=Clock(in_pause=claims_and_lands))

    assert [r.precondition for r in refused.value.refusals] == [Precondition.OTHERS_LIVE]
    assert (world.remote.ref(BRANCH), world.head()) == (world.reported, world.reported)
    assert (PULL, turn.LABEL) not in world.forge.carried
    world.unmerged()


def test_a_pull_request_merged_by_hand_in_the_wait_for_the_turn_is_closed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    _behind_another_merge(world)

    def merged_by_hand() -> None:
        _merge_ahead(world)
        world.forge.requests[PULL] = replace(world.forge.requests[PULL], state='MERGED')

    _ = world.merge(clock=Clock(in_pause=merged_by_hand))

    assert world.forge.merges == 0
    assert not world.dispatches()


def test_a_merge_that_stops_ends_its_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)
    world.forge.defined.add(turn.LABEL)
    world.forge.reports = [[Check('checks', Bucket.FAIL)]]
    held: list[bool] = []
    world.forge.in_wait = lambda: held.append((PULL, turn.LABEL) in world.forge.carried)

    with pytest.raises(Stopped):
        _ = world.merge()

    assert held == [True]
    assert not world.forge.carried
    world.unmerged()


def test_a_merge_takes_no_turn_where_the_repository_has_no_label_for_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch)
    world.review(world.reported)

    _ = world.merge()

    world.landed()
    assert not world.forge.carried and not world.forge.defined
