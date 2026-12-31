"""`dispatch push`, with the pinned `jj` against a bare repository that is the forge.

Each case stands in a workspace a builder made, as AGENTS.md has it, and ends
with what the forge's branch holds, since a push `jj` ends well can have sent
nothing or taken a round away. Where a refusal names a command, the case runs
it as printed and pushes again: a remedy that does not lead to a push is a
wrong one.
"""

from __future__ import annotations

import logging
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pinned_tools
import pytest
from memory_forge import Remote, alone, cloned, made_once, plain, run

from kluster.lib import workstation
from kluster.scripts.dispatch import cli
from kluster.scripts.dispatch.merge import Jj
from kluster.scripts.dispatch.push import Bookmark, Checkout

BRANCH = 'b-1494/push.1'


@dataclass
class Desk:
    """A workspace of the checkout, and what `dispatch push` run there did."""

    remote: Remote
    checkout: Path
    root: Path
    monkeypatch: pytest.MonkeyPatch
    capsys: pytest.CaptureFixture[str]
    caplog: pytest.LogCaptureFixture

    def jj(self, *args: str) -> str:
        return run(self.root, 'jj', *args)

    def write(self, name: str, text: str | None = None) -> None:
        _ = (self.root / f'{name}.txt').write_text(text or f'{name}\n')

    def commit(self, name: str, text: str | None = None) -> None:
        self.write(name, text)
        _ = self.jj('describe', '-m', name)
        _ = self.jj('new')

    def head(self, revset: str = '@-') -> str:
        return self.jj('log', '--no-graph', '-r', revset, '-T', 'commit_id')

    def push(self, *args: str, branch: str = BRANCH) -> str | None:
        """The last line the command printed; None where it was refused."""
        self.caplog.clear()
        self.monkeypatch.setattr(workstation, 'repo_root', lambda: self.root)
        status = cli.main(['push', branch, *args])
        out = self.capsys.readouterr().out
        assert (status == cli.DONE) == bool(out)
        return out.splitlines()[-1] if out else None

    def pushed(self, *args: str, branch: str = BRANCH) -> None:
        """Push, and find `@-` on the forge under the full SHA the command printed."""
        printed = self.push(*args, branch=branch)
        assert printed == self.head(), self.caplog.text
        assert self.remote.ref(branch) == printed

    def refused(self, *args: str, branch: str = BRANCH) -> str:
        """Push, and find it refused with every branch of the forge where it was; what it said."""
        before = self.branches()
        assert self.push(*args, branch=branch) is None
        assert self.branches() == before
        return self.caplog.text

    def branches(self) -> str:
        return run(self.remote.bare, 'git', 'for-each-ref')

    def beside(self, name: str) -> Desk:
        """Another agent's workspace of the same checkout."""
        root = self.checkout / '.claude' / 'workspaces' / name
        _ = run(self.checkout, 'jj', 'workspace', 'add', '-r', 'main', str(root))
        return Desk(self.remote, self.checkout, root, self.monkeypatch, self.capsys, self.caplog)

    def main_moves(self) -> None:
        """Another change lands on `main`, and the dispatcher fetches it."""
        _ = self.remote.commit('main', 'base.txt', 'base.txt once main moved\n')
        _ = run(self.checkout, 'jj', 'git', 'fetch')
        _ = self.jj('workspace', 'update-stale')


@pytest.fixture
def worktree() -> bool:
    """Whether the workspace is a git worktree, as `jj` makes one unless it is told otherwise."""
    return True


#: For a case that has every command the push runs, in a workspace of each kind.
BOTH = pytest.mark.parametrize('worktree', [True, False])


@pytest.fixture
def desks(
    worktree: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> Callable[..., Desk]:
    """Makes the desk of the case, with a commit pushed in a round of its own for each name it is given."""
    pinned_tools.require('jj')
    caplog.set_level(logging.INFO)
    alone(tmp_path, monkeypatch)

    def at(repositories: tuple[Remote, Path]) -> Desk:
        remote, checkout = repositories
        return Desk(remote, checkout, checkout.parent / 'desk', monkeypatch, capsys, caplog)

    def empty(directory: Path) -> None:
        # Outside the primary, a workspace that is no worktree has no git repository above it to answer in its place.
        desk, kind = at(plain(directory)), [] if worktree else ['--no-colocate']
        _ = run(desk.checkout, 'jj', 'workspace', 'add', *kind, '-r', 'main', str(desk.root))
        assert (desk.root / '.git').exists() == worktree

    def made(*rounds: str) -> Desk:
        def pushed(directory: Path) -> None:
            desk = at(made_once(directory, f'desk-{worktree}', empty))
            for name in rounds:
                desk.commit(name)
                desk.pushed()

        return at(made_once(tmp_path, f'desk-{worktree}-{"-".join(rounds)}', pushed))

    return made


@pytest.fixture
def desk(desks: Callable[..., Desk]) -> Desk:
    """A desk with no work yet."""
    return desks()


@pytest.fixture
def standing(desks: Callable[..., Desk]) -> Desk:
    """A desk whose branch is on the forge with two rounds of a commit each."""
    return desks('one', 'two')


@BOTH
def test_a_branch_goes_up_round_by_round(standing: Desk) -> None:
    standing.commit('three')
    standing.commit('four')
    standing.pushed()


# -- what is refused, with the way on ------------------------------------------


def _left_in_the_working_copy(desk: Desk) -> None:
    desk.write('three')
    _ = desk.jj('describe', '-m', 'three')


def _under_an_empty_commit(desk: Desk) -> None:
    desk.commit('three')
    _ = desk.jj('new')


def _committed_beside(desk: Desk) -> None:
    _ = desk.jj('new', 'main')
    desk.commit('three')


def _below_the_head(desk: Desk) -> None:
    _ = desk.jj('new', f'{BRANCH}-')


def _abandoned_the_head(desk: Desk) -> None:
    """`jj` takes the bookmark away with the commit, and a push of its own then deletes the branch."""
    _ = desk.jj('abandon', '@-')
    desk.commit('two again')


def _abandoned_a_lower_commit(desk: Desk) -> None:
    _ = desk.jj('abandon', '@--')


def _dropped_a_commit_in_a_rebase(desk: Desk) -> None:
    desk.main_moves()
    _ = desk.jj('rebase', '-r', BRANCH, '-d', 'main')
    _ = desk.jj('new', BRANCH)


STANDING = [
    _left_in_the_working_copy,
    _under_an_empty_commit,
    _committed_beside,
    _below_the_head,
    _abandoned_the_head,
    _abandoned_a_lower_commit,
    _dropped_a_commit_in_a_rebase,
]


@pytest.mark.parametrize('state', STANDING)
def test_a_round_that_is_none_is_refused_and_the_command_named_mends_it(
    standing: Desk, state: Callable[[Desk], None]
) -> None:
    state(standing)
    named = re.findall(r'`(jj [^`]+)`', standing.refused())
    assert named
    _ = standing.jj(*shlex.split(named[0])[1:])
    if state is _below_the_head:
        standing.commit('three')
    standing.pushed()
    held = run(standing.remote.bare, 'git', 'ls-tree', '--name-only', BRANCH).split()
    assert {'one.txt', 'two.txt'} <= set(held)


def test_a_first_round_left_in_the_working_copy_is_refused(desk: Desk) -> None:
    desk.write('one')
    assert 'jj new' in desk.refused()


def test_a_workspace_with_no_work_makes_no_branch(desk: Desk) -> None:
    assert 'no work here' in desk.refused()


def test_work_beside_the_branch_does_not_take_its_place_on_request(standing: Desk) -> None:
    _committed_beside(standing)
    assert 'is not on' in standing.refused('--drop')


def test_a_push_that_carries_nothing_fails(standing: Desk) -> None:
    assert 'nothing to push' in standing.refused()


def test_main_is_no_branch_to_push(desk: Desk) -> None:
    desk.commit('one')
    assert 'landing' in desk.refused(branch='main')


def test_the_primary_is_told_so(standing: Desk) -> None:
    primary = Desk(
        standing.remote,
        standing.checkout,
        standing.checkout,
        standing.monkeypatch,
        standing.capsys,
        standing.caplog,
    )
    _ = primary.jj('new', BRANCH)
    primary.commit('three')
    assert 'is the primary' in primary.refused()


# -- a name that is another's --------------------------------------------------


def test_a_name_only_the_forge_has_is_anothers(desk: Desk) -> None:
    other = cloned(desk.remote, 'elsewhere')
    _ = (other / 'other.txt').write_text('other\n')
    _ = run(other, 'jj', 'describe', '-m', 'other')
    _ = run(other, 'jj', 'git', 'push', '--named', f'{BRANCH}=@')
    desk.commit('one')
    assert 'another name' in desk.refused()
    _ = run(desk.checkout, 'jj', 'git', 'fetch')
    assert 'another name' in desk.refused()


def test_a_name_that_stands_here_unpushed_is_refused(desk: Desk) -> None:
    other = desk.beside('other')
    other.commit('other')
    _ = other.jj('bookmark', 'create', BRANCH, '-r', '@-')
    _ = desk.jj('new', BRANCH)
    desk.commit('one')
    assert 'takes another' in desk.refused()


def test_a_branch_moved_from_elsewhere_is_left_to_the_dispatchers_fetch(standing: Desk) -> None:
    _ = standing.remote.commit(BRANCH, 'other.txt', 'other\n')
    standing.commit('three')
    assert 'fetch' in standing.refused()


def test_a_branch_moved_here_and_elsewhere_is_left_to_the_dispatcher(standing: Desk) -> None:
    _ = standing.jj('describe', '-r', '@-', '-m', 'two, in other words')
    _ = standing.remote.commit(BRANCH, 'other.txt', 'other\n')
    _ = run(standing.checkout, 'jj', 'git', 'fetch')
    _ = standing.jj('workspace', 'update-stale')
    assert 'points at two commits' in standing.refused()


def test_a_working_copy_on_two_heads_is_refused(desk: Desk) -> None:
    desk.commit('one')
    one = desk.head()
    _ = desk.jj('new', 'main')
    desk.commit('two')
    _ = desk.jj('new', one, '@-')
    assert '2 parents' in desk.refused()


def test_a_branch_the_forge_no_longer_has_takes_no_more_work(standing: Desk) -> None:
    _ = run(standing.remote.bare, 'git', 'update-ref', '-d', f'refs/heads/{BRANCH}')
    standing.commit('three')
    assert 'no longer' in standing.refused()


# -- a move that is not forward -------------------------------------------------


def _folded(desk: Desk) -> None:
    _ = desk.jj('squash', '--from', '@-', '--into', '@--', '--use-destination-message')


def _redescribed(desk: Desk) -> None:
    _ = desk.jj('describe', '-r', '@--', '-m', 'one, in other words')


def _rebased(desk: Desk) -> None:
    desk.main_moves()
    _ = desk.jj('rebase', '-b', '@', '-d', 'main')


def _redone_to_the_same_files(desk: Desk) -> None:
    _ = desk.jj('abandon', '@-')
    desk.commit('two')


@pytest.mark.parametrize('rewrite', [_folded, _redescribed, _rebased, _redone_to_the_same_files])
def test_a_rewrite_that_keeps_the_files_is_said_to_lose_nothing(
    standing: Desk, rewrite: Callable[[Desk], None]
) -> None:
    was = standing.remote.ref(BRANCH)
    rewrite(standing)
    standing.pushed()
    assert f'not forward from {was}' in standing.caplog.text
    assert 'lost nothing' in standing.caplog.text


def _another_commit(desk: Desk) -> None:
    desk.commit('three')


def _once_read(desk: Desk, happens: Callable[[], object]) -> None:
    """Have `happens`, and the dispatcher's fetch after it, right after a push has read where the branch is."""
    read, done = Checkout.bookmarks, list[object]()

    def bookmarks(checkout: Checkout, branch: str) -> dict[str, Bookmark]:
        seen = read(checkout, branch)
        if not done:
            done.append(happens())
            _ = run(desk.checkout, 'jj', 'git', 'fetch')
        return seen

    desk.monkeypatch.setattr(Checkout, 'bookmarks', bookmarks)


@pytest.mark.parametrize('work', [_another_commit, _folded, _redone_to_the_same_files])
def test_what_is_pushed_and_fetched_while_the_command_runs_stays_on_the_forge(
    standing: Desk, work: Callable[[Desk], None]
) -> None:
    """The bookmark is set over the fetched one, stands on the work already, or was gone."""
    work(standing)
    _once_read(standing, lambda: standing.remote.commit(BRANCH, 'other.txt', 'other\n'))
    assert standing.push() is None
    other = run(standing.remote.other, 'git', 'rev-parse', 'HEAD').strip()
    assert standing.remote.ref(BRANCH) == other
    # Nor does the same command run again take it for work of this branch.
    _ = standing.refused()


def test_a_branch_deleted_while_the_command_runs_is_not_made_again(desk: Desk) -> None:
    """The work was redone whole, so the fetch rewrites nothing it stands on and leaves `jj` nothing to refuse."""
    desk.commit('one')
    desk.pushed()
    _ = desk.jj('abandon', '@-')
    desk.commit('one')
    _once_read(desk, lambda: run(desk.remote.bare, 'git', 'update-ref', '-d', f'refs/heads/{BRANCH}'))
    assert desk.push() is None
    assert BRANCH not in desk.branches()
    assert 'no longer has it' in desk.caplog.text
    _ = desk.refused()


def _amended_by_a_fold(desk: Desk) -> None:
    desk.write('one', 'one, amended\n')
    _ = desk.jj('squash', '--into', '@--')


def _a_line_taken_out_of_a_fold(desk: Desk) -> None:
    desk.commit('two', 'two, amended\n')
    _folded(desk)


def _rebased_over_a_conflict(desk: Desk) -> None:
    desk.write('base', 'base.txt as the branch has it\n')
    _ = desk.jj('describe', '-m', 'base')
    _ = desk.jj('new')
    desk.pushed()
    desk.main_moves()
    _ = desk.jj('rebase', '-b', '@', '-d', 'main')
    desk.write('base', 'base.txt as both have it\n')
    _ = desk.jj('squash')


@BOTH
@pytest.mark.parametrize(
    ('rewrite', 'path'),
    [
        (_amended_by_a_fold, 'one.txt'),
        (_a_line_taken_out_of_a_fold, 'two.txt'),
        (_rebased_over_a_conflict, 'base.txt'),
    ],
)
def test_a_rewrite_that_changed_a_file_names_it_and_does_not_guess(
    standing: Desk, rewrite: Callable[[Desk], None], path: str
) -> None:
    rewrite(standing)
    standing.pushed()
    said = standing.caplog.text
    assert f'had them: {path}' in said
    assert 'cannot tell' in said
    shown = re.search(r'`git (diff \w+ \w+)`', said)
    assert shown is not None
    assert path in run(standing.checkout, 'git', *shown[1].split())


def test_a_stacked_branch_has_what_landed_from_under_it(desk: Desk) -> None:
    """A landing makes the lower commit anew on `main`, under its change id, and the upper one is amended on it."""
    lower = desk.beside('lower')
    lower.commit('lower')
    lower.pushed(branch='b-lower')
    _ = desk.jj('new', 'b-lower')
    desk.commit('upper')
    desk.pushed()
    main = desk.remote.commit('main', 'base.txt', 'base.txt once main moved\n')
    lander = Jj(desk.checkout)
    lander.fetch()
    landed = lander.rebuild([desk.remote.ref('b-lower')], main)
    assert landed is not None
    lander.push({'main': (main, landed)})
    lander.fetch()
    _ = desk.jj('workspace', 'update-stale')
    _ = desk.jj('rebase', '-r', f'{BRANCH}::@', '-d', 'main')
    desk.write('upper', 'upper, amended\n')
    _ = desk.jj('squash')
    desk.pushed()
    assert 'had them: upper.txt.' in desk.caplog.text


def test_a_commit_that_is_meant_to_go_goes_where_that_is_asked(standing: Desk) -> None:
    lost = standing.head('@--')
    _abandoned_a_lower_commit(standing)
    assert lost[:12] in standing.refused()
    standing.pushed('--drop')
    assert lost[:12] in standing.caplog.text
    # The last commit going leaves nothing new to push but the branch without it.
    standing.commit('three')
    standing.pushed()
    _ = standing.jj('abandon', '@-')
    _ = standing.refused()
    standing.pushed('--drop')
