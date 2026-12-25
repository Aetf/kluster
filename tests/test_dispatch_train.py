"""`dispatch merge` of several pull requests as one train, run with the pinned `jj` against `memory_forge`'s git remote.

Each member has an issue, a record, a branch and a review of its own, and
adds a file of its own, so what landed is read off `main`. Every wait runs on
a clock of the case's own, which only a pause advances. What one pull request
does alone is `test_dispatch_merge`'s.
"""

from __future__ import annotations

import shlex
import signal
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pinned_tools
import pytest
from memory_forge import BODY, PASSED, PREVIEWED, RUN, Clock, RemoteForge, repositories, run

from kluster.scripts.dispatch import brief, claim, cli, ready, record, train, turn
from kluster.scripts.dispatch.claim import Refused
from kluster.scripts.dispatch.forge import Bucket, Check, Comment, ForgeError, Landing, Milestone, PullRequest
from kluster.scripts.dispatch.merge import Asked, Jj, Stopped
from kluster.scripts.dispatch.products import Products

PARALLEL = 'Parallel — non-blocking'
SESSION = 'session-of-the-dispatcher'
#: A session that holds nothing here.
ELSEWHERE = 'session-of-another-machine'
RED = [Check('checks', Bucket.FAIL), Check('changes', Bucket.PASS)]
RED_PREVIEW = Check('preview (k8s-base)', Bucket.FAIL, RUN)
#: The members, by the name each case gives them.
A, B, C = 'a', 'b', 'c'


@pytest.fixture(scope='module', autouse=True)
def pinned_jj() -> None:
    """The pinned `jj`, refused when missing rather than skipped."""
    pinned_tools.require('jj')


@dataclass
class Member:
    """A pull request ready to land: its issue, its number, its branch, and the head its builder reported."""

    issue: int
    number: int
    branch: str
    reported: str
    #: The operator's word given with it, and the preview it names.
    word: str | None = None
    past: str | None = None

    def asked(self) -> Asked:
        return Asked.of(self.number, self.reported, operator_word=self.word, past=(self.past,) if self.past else ())


class Killed(BaseException):
    """The command's process ending where it stands, which no handler of its own runs after."""


@dataclass(frozen=True)
class Doomed(Jj):
    """A checkout no command reaches any longer once the process that ran them was killed."""

    dead: list[bool] = field(default_factory=list[bool])

    def _run(self, *args: str, program: str = 'jj', answers: Collection[int] = (0,)) -> str:
        if self.dead:
            raise Killed
        return super()._run(*args, program=program, answers=answers)


@dataclass
class World:
    """The forge, the dispatcher's checkout, and the members."""

    checkout: Path
    forge: RemoteForge
    built: Products
    members: dict[str, Member] = field(default_factory=dict[str, Member])

    def add(self, name: str, files: dict[str, str] | None = None, on: str = 'main@origin') -> None:
        """A reviewed pull request that adds `<name>.txt` and `files`, in one commit on `on`, under a claim."""
        index = len(self.members)
        issue, number, branch, workspace = 900 + index, 4900 + index, f'the-{name}', f'b-{name}'
        _ = run(self.checkout, 'jj', 'workspace', 'add', '-r', on, str(self.place(name)))
        self.members[name] = Member(issue, number, branch, '')
        self.build(name, {f'{name}.txt': f'the work of {name}\n'} | (files or {}), on)
        self.push(name)

        self.forge.add(issue, PARALLEL, 'area/ops', 'kind/task')
        front = f'issue: {issue}\ndone: It lands.\nworkspace: {workspace}\n'
        self.claim(issue, f'{front}role: builder\nowned: [{name}.txt]\ncloses: true\nbranch: {branch}\n')
        body = BODY.format(line=f'Closes Aetf/kluster-ops#{issue}')
        self.forge.requests[number] = PullRequest(number, f'the {name}', body, 'OPEN', branch, '', '', ())
        self.report(name)
        self.claim(issue, f'{front}role: review\nowned: []\npr: {number}\n')

    def place(self, name: str) -> Path:
        """The member's workspace."""
        return self.checkout / '.claude' / 'workspaces' / f'b-{name}'

    def build(self, name: str, files: dict[str, str], on: str) -> None:
        """Commit `files` on `on` in the member's workspace, and have its bookmark name that commit."""
        place = self.place(name)
        _ = run(place, 'jj', 'workspace', 'update-stale')
        _ = run(place, 'jj', 'new', on, '-m', f'the work of {name}')
        for path, text in files.items():
            _ = (place / path).write_text(text)
        _ = run(place, 'jj', 'bookmark', 'set', self.members[name].branch, '-r', '@')
        _ = run(place, 'jj', 'new')

    def push(self, name: str) -> None:
        _ = run(self.checkout, 'jj', 'git', 'push', '--bookmark', self.members[name].branch)

    def report(self, name: str) -> None:
        """The member's branch as it stands here is reported, and a review reads it."""
        member = self.members[name]
        member.reported = self.here(member.branch)
        review = Comment(f'## Review\n\nReviewed head: `{member.reported}`.\n\n**Verdict: approve.**', mine=True)
        held = self.forge.requests[member.number]
        self.forge.requests[member.number] = replace(held, comments=(*held.comments, review))

    def here(self, revision: str) -> str:
        """The commit `revision` names in the dispatcher's checkout."""
        return run(self.checkout, 'jj', 'log', '-r', revision, '--no-graph', '-T', 'commit_id')

    def becomes(self, name: str, *, state: str = 'OPEN', draft: bool = False, into: str = 'main') -> None:
        """The member's pull request, changed on the forge."""
        number = self.members[name].number
        self.forge.requests[number] = replace(self.forge.requests[number], state=state, draft=draft, into=into)

    def claim(self, issue: int, front: str) -> None:
        path = self.checkout.parent / 'brief.md'
        _ = path.write_text(f'---\n{front}---\n')
        dispatch = claim.Dispatch(brief.read(path.read_bytes()), SESSION)
        _ = claim.claim(self.forge, dispatch, issue, frozenset({'AGENTS.md'}))

    def merge(self, *names: str, repository: Jj | None = None) -> None:
        asked = [self.members[name].asked() for name in names]
        checkout = repository or Jj(self.checkout)
        train.land(self.forge, checkout, asked, SESSION, wait=Clock().wait(), built=self.built)

    def head(self, name: str) -> str:
        return self.forge.pull_request(self.members[name].number).head

    def main(self) -> list[str]:
        """The files on `main` that members added."""
        assert self.forge.remote is not None
        listed = run(self.forge.remote.bare, 'git', 'ls-tree', '--name-only', 'main').split()
        return [name for name in self.members if f'{name}.txt' in listed]

    def alone(self, name: str, under: str = 'main') -> None:
        """The member's branch on the forge is its one commit, on `under` alone."""
        assert self.forge.remote is not None
        bare, branch = self.forge.remote.bare, self.members[name].branch
        assert run(bare, 'git', 'rev-parse', f'{branch}~1') == run(bare, 'git', 'rev-parse', under)
        assert run(bare, 'git', 'diff', '--name-only', under, branch).split() == [f'{name}.txt']

    def ended(self, *names: str) -> None:
        """Each member merged, with its dispatch ended and its workspace gone, and every other one is open and live."""
        for name, member in self.members.items():
            live = record.dispatches(member.issue, self.forge.comments(member.issue))
            standing = (self.checkout / '.claude' / 'workspaces' / f'b-{name}').exists()
            state = self.forge.requests[member.number].state
            assert (state, bool(live), standing) == (
                ('MERGED', False, False) if name in names else ('OPEN', True, True)
            ), name
        assert not self.forge.carried or {number for number, _ in self.forge.carried} <= {
            self.members[name].number for name in names
        }

    def end_record(self, name: str) -> record.Record:
        issue = self.members[name].issue
        records = [record.parse(issue, comment) for comment in self.forge.comments(issue)]
        [ended] = [read for read in records if read is not None and read.event is record.Event.END]
        return ended


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A repository whose merges take turns, and no member yet."""
    remote, checkout = repositories(tmp_path, monkeypatch)
    forge = RemoteForge(remote=remote)
    forge.milestones_[PARALLEL] = Milestone(PARALLEL, open=True, description='Beside the mainline.')
    forge.defined.add(turn.LABEL)
    return World(checkout, forge, Products(tmp_path / 'dispatch'))


def _three(world: World) -> None:
    """Three members, the last built on the second, and `main` moved since."""
    world.add(A)
    world.add(B)
    world.add(C, on='the-b')
    _moves(world)()


def _moves(world: World, path: str = 'base.txt', text: str = 'base.txt once main moved\n') -> Callable[[], str]:
    """Another merge landing on `main`."""
    remote = world.forge.remote
    assert remote is not None
    return lambda: remote.commit('main', path, text)


def test_a_train_lands_by_one_move_of_main_on_the_checks_of_its_top(world: World) -> None:
    _three(world)
    seen: list[list[str]] = []
    world.forge.before_merge = lambda: seen.append([world.head(name) for name in (A, B, C)])

    world.merge(A, B, C)

    world.ended(A, B, C)
    assert world.main() == [A, B, C]
    [move], [[a, b, c]] = world.forge.moves, seen
    assert (move.after, world.forge.merges) == (c, 1)
    # Each stands on the one below it, and the runs of all but the top were cancelled.
    assert run(world.checkout, 'git', 'rev-list', '--reverse', f'{move.before}..{c}').split() == [a, b, c]
    assert sorted(world.forge.cancelled) == sorted([a, b])


def test_a_run_at_a_head_this_command_did_not_push_is_left_to_go_on(world: World) -> None:
    world.add(A)
    world.add(B)

    world.merge(A, B)

    world.ended(A, B)
    assert not world.forge.cancelled


def test_a_red_top_lands_nothing_and_puts_every_member_back_on_main_alone(world: World) -> None:
    _three(world)
    world.forge.reports = [RED]
    pushed: list[str] = []
    world.forge.in_wait = lambda: pushed.extend(world.head(name) for name in (A, B, C))

    with pytest.raises(Stopped, match='Nothing was merged') as stopped:
        world.merge(A, B, C)

    assert not world.forge.moves and not world.forge.carried
    world.ended()
    world.alone(A)
    world.alone(B)
    world.alone(C, 'the-b')
    # Each has a head no run was cancelled at, and the stop says which.
    assert not {world.head(name) for name in (A, B, C)} & {*pushed, *world.forge.cancelled}
    assert all(
        f'#{m.number} is put back by itself, on the forge at {world.head(n)}' in str(stopped.value)
        for n, m in world.members.items()
    )

    world.forge.reports = [PASSED]
    world.merge(B, C)
    world.ended(B, C)
    assert world.main() == [B, C]


def _killed(world: World, *names: str) -> None:
    """The command killed in the wait on the top's checks: its stack stands on the forge, and its labels with it."""
    doomed = Doomed(world.checkout)

    def kill() -> None:
        # The first read of the top's checks follows the cancelling.
        doomed.dead.append(True)
        raise Killed

    world.forge.in_wait = kill
    with pytest.raises(Killed):
        world.merge(*names, repository=doomed)
    for name in names:
        world.forge.label_pull(world.members[name].number, turn.LABEL)


@pytest.mark.parametrize('names', [(A, B, C), (A,), (B, C), (B, A)], ids='-'.join)
def test_the_stack_a_killed_run_left_is_taken_up_by_the_next_one(world: World, names: Sequence[str]) -> None:
    _three(world)
    _killed(world, A, B, C)
    assert len(world.forge.cancelled) == 2

    if names == (A, B, C):
        world.merge(*names)
    else:
        # What the killed run's other members had on their labels is another merge's to pass.
        for name in {A, B, C} - set(names):
            world.forge.unlabel_pull(world.members[name].number, turn.LABEL)
        world.merge(*names)

    world.ended(*names)
    assert world.main() == sorted(names)


def test_a_red_top_after_a_killed_run_leaves_no_member_with_its_runs_cancelled(world: World) -> None:
    _three(world)
    _killed(world, A, B, C)
    world.forge.reports = [RED]

    with pytest.raises(Stopped):
        world.merge(A, B, C)

    assert not {world.head(name) for name in (A, B, C)} & set(world.forge.cancelled)
    world.alone(A)
    world.alone(B)
    world.alone(C, 'the-b')


def test_a_termination_puts_every_member_back(world: World) -> None:
    _three(world)
    world.forge.in_wait = lambda: signal.raise_signal(signal.SIGTERM)

    with pytest.raises(SystemExit):
        world.merge(A, B, C)

    world.ended()
    assert not world.forge.carried
    world.alone(A)
    world.alone(B)
    world.alone(C, 'the-b')


def test_a_conflicting_member_is_left_out_with_what_is_built_on_it_and_the_rest_land(world: World) -> None:
    world.add(A, {'shared.txt': 'as a has it\n'})
    world.add(B, {'shared.txt': 'as b has it\n'})
    world.add(C, on='the-b')
    world.add('d')
    _moves(world)()
    held: list[list[int]] = []
    world.forge.in_wait = lambda: held.append([number for number, _ in world.forge.carried])

    with pytest.raises(Stopped) as stopped:
        world.merge(A, B, C, 'd')

    world.ended(A, 'd')
    assert world.main() == [A, 'd']
    # The two hold no turn in the wait, where the top is labeled first, and nothing was pushed to them.
    assert held == [[world.members['d'].number, world.members[A].number]]
    assert [world.head(name) for name in (B, C)] == [world.members[name].reported for name in (B, C)]
    b, c = world.members[B].number, world.members[C].number
    assert f'#{b} is left out, since it conflicts with #{world.members[A].number}' in str(stopped.value)
    assert f'#{c} is left out, since it is built on #{b}' in str(stopped.value)


def test_a_member_that_conflicts_once_main_moved_is_put_back_out_of_the_train(world: World) -> None:
    _three(world)
    world.forge.before_merge = _moves(world, 'a.txt', 'as main has it\n')

    with pytest.raises(Stopped, match='conflicts with main'):
        world.merge(A, B, C)

    world.ended(B, C)
    assert world.forge.remote is not None
    changed = run(world.forge.remote.bare, 'git', 'diff', '--name-only', 'the-a~1', 'the-a').split()
    assert changed == ['a.txt']
    assert run(world.forge.remote.bare, 'git', 'merge-base', 'the-a', 'main') == run(
        world.forge.remote.bare, 'git', 'rev-parse', 'the-a~1'
    )
    # What was pushed is not in conflict, at a head no run was cancelled at.
    assert world.head(A) not in world.forge.cancelled


def test_main_moving_under_a_train_stacks_it_again(world: World) -> None:
    _three(world)
    world.forge.before_merge = _moves(world, 'between.txt', 'another merge\n')

    world.merge(A, B, C)

    world.ended(A, B, C)
    assert world.forge.merges == 2
    # The runs of the first stack's top are the forge's to supersede.
    assert len(set(world.forge.cancelled)) == 4


def test_a_member_someone_else_moved_in_the_wait_lands_nothing_and_is_left_where_it_is(world: World) -> None:
    _three(world)
    remote = world.forge.remote
    assert remote is not None
    world.forge.in_wait = lambda: remote.commit('the-a', 'a.txt', 'another change\n')

    with pytest.raises(Stopped, match='someone else moved the branch') as stopped:
        world.merge(A, B, C)

    world.ended()
    assert f'#{world.members[A].number} is left as it is' in str(stopped.value)
    assert f'#{world.members[B].number} is put back by itself' in str(stopped.value)
    assert run(remote.bare, 'git', 'show', 'the-a:a.txt') == 'another change\n'
    world.alone(B)
    world.alone(C, 'the-b')


def test_a_pull_request_built_on_a_member_that_landed_lands_after_it(world: World) -> None:
    """The landing's base, as the forge gives it, is the `main` below the whole train."""
    _three(world)
    world.merge(A, B)
    world.ended(A, B)

    world.merge(C)

    world.ended(A, B, C)
    assert world.main() == [A, B, C]


def test_a_red_preview_goes_past_only_on_a_word_given_with_every_member(world: World) -> None:
    _three(world)
    world.forge.previews = [[*PREVIEWED, RED_PREVIEW]]
    a, *above = world.members.values()
    for member in above:
        member.word, member.past = f'go past it for {member.branch}', RED_PREVIEW.name

    with pytest.raises(Stopped, match=f'for #{a.number}') as stopped:
        world.merge(A, B, C)
    assert not any(f'for #{member.number}' in str(stopped.value) for member in above)
    assert not world.forge.moves

    a.word, a.past = 'go past it for the first too', RED_PREVIEW.name
    world.merge(A, B, C)

    world.ended(A, B, C)
    for name, member in world.members.items():
        waiver = world.end_record(name).waiver
        assert waiver is not None and waiver.quote == member.word
        [passed] = waiver.passed
        assert RED_PREVIEW.name in passed


@pytest.mark.parametrize('red', [False, True], ids=['green', 'red'])
def test_a_member_closed_out_by_another_session_is_judged_by_the_previews_of_the_top(
    world: World, tmp_path: Path, red: bool
) -> None:
    """Its own previews were cancelled, which asks neither for a run nor for a word.

    The session has a repository that holds none of the commits, and the word
    a red one went past is the ready record's.
    """
    _three(world)
    a = world.members[A]
    if red:
        world.forge.previews = [[RED_PREVIEW]]
        for member in world.members.values():
            member.word, member.past = 'go past it', RED_PREVIEW.name
    world.forge.fail = {'end-record'}

    with pytest.raises(Stopped, match=f'#{a.number} is merged, and its close-out stopped'):
        world.merge(A, B, C)
    assert world.end_record(C).event is record.Event.END

    elsewhere = tmp_path / 'elsewhere'
    _ = run(tmp_path, 'jj', 'git', 'init', '--colocate', str(elsewhere))
    asked = [Asked.of(a.number, a.reported)]
    train.land(world.forge, Jj(elsewhere), asked, ELSEWHERE, wait=Clock().wait(), built=world.built)
    assert (world.end_record(A).waiver is not None) == red

    world.merge(A)
    world.ended(A, B, C)


def test_a_close_out_on_another_machine_than_the_landings_removes_what_stands_there(
    world: World, tmp_path: Path
) -> None:
    """The machine never held the commit that landed: its workspaces stand on the head that was reviewed, and on `main`."""
    world.add(A)
    _moves(world)()
    a, assigned = world.members[A], 'r-a'
    _ = run(world.checkout, 'jj', 'workspace', 'add', '-r', 'main@origin', str(world.place(A).with_name(assigned)))
    world.claim(a.issue, f'issue: {a.issue}\ndone: x\nworkspace: {assigned}\nrole: review\nowned: []\npr: {a.number}\n')
    assert world.forge.remote is not None
    _ = run(tmp_path, 'jj', 'git', 'clone', '--colocate', str(world.forge.remote.bare), str(tmp_path / 'elsewhere'))
    _ = run(tmp_path / 'elsewhere', 'jj', 'bookmark', 'track', f'{a.branch}@origin')
    world.merge(A, repository=Jj(tmp_path / 'elsewhere'))
    assert world.place(A).exists() and world.place(A).with_name(assigned).exists()

    world.merge(A)

    world.ended(A)
    assert not world.place(A).with_name(assigned).exists()


def test_a_landing_older_than_the_moves_the_forge_lists_is_judged_by_its_own_previews(world: World) -> None:
    """Each move that is listed holds its head, and brought another pull request, whose previews say nothing of it."""
    world.add(A)
    world.add(B)
    world.forge.fail = {'end-record'}
    with pytest.raises(Stopped, match='close-out stopped'):
        world.merge(A)
    world.merge(B)
    _ = world.forge.moves.pop()
    checks = world.forge.checks
    judged: list[int] = []
    world.forge.checks = lambda number: judged.append(number) or checks(number)

    world.merge(A)

    world.ended(A, B)
    assert judged == [world.members[A].number]


def test_a_member_its_check_refuses_stops_the_train_with_nothing_changed(world: World) -> None:
    _three(world)
    b = world.members[B]
    world.forge.requests[b.number] = replace(world.forge.requests[b.number], comments=())

    with pytest.raises(Refused) as refused:
        world.merge(A, B, C)

    [refusal] = refused.value.refusals
    assert refusal.detail.startswith(f'#{b.number}: ')
    assert [world.head(name) for name in (A, B, C)] == [m.reported for m in world.members.values()]
    assert not world.forge.carried


def _asked(count: int) -> list[Asked]:
    return [Asked(number, f'{number:040x}') for number in range(1, count + 1)]


@pytest.mark.parametrize(
    'names', [lambda: _asked(train.TRAIN + 1), lambda: _asked(1) * 2], ids=['too-many', 'one-twice']
)
def test_what_makes_no_train_is_refused(world: World, names: Callable[[], list[Asked]]) -> None:
    with pytest.raises(train.NoTrain):
        train.land(world.forge, Jj(world.checkout), names(), SESSION, built=world.built)


def test_a_member_named_below_the_one_it_is_built_on_is_refused(world: World) -> None:
    _three(world)

    with pytest.raises(train.NoTrain, match='the lower goes first'):
        world.merge(C, B)


def test_the_command_line_gives_each_member_what_it_takes_alone() -> None:
    asked = [
        Asked.of(1, 'a' * 40, remains='the live drill'),
        Asked.of(2, 'b' * 40, operator_word="it's red outside", past=['preview (dns)', 'preview (cloud)']),
        Asked.of(3, 'c' * 40),
    ]

    given = shlex.split('merge ' + ' --then '.join(one.arguments() for one in asked))

    assert cli.asked(cli.parse(given)) == asked


@dataclass(frozen=True)
class Raced(Jj):
    """A checkout whose store a builder works in beside the command, once: at the first push, or at the last rebase."""

    during: str = ''
    #: What the builder does; it answers whether this was the time for it.
    build: Callable[[str], bool] = lambda _: False

    def rebase(self, branch: str, tip: str, count: int, onto: str) -> None:
        super().rebase(branch, tip, count, onto)
        _ = self.during == 'rebase' and self.build(branch)

    def push(self, branches: Collection[str]) -> None:
        _ = self.during == 'push' and self.build('')
        super().push(branches)


@pytest.mark.parametrize('names', [(A,), (A, B)], ids='-'.join)
def test_a_commit_added_between_the_comparison_and_the_push_does_not_land(world: World, names: Sequence[str]) -> None:
    for name in names:
        world.add(name)
    _moves(world)()
    top = names[-1]
    added: list[str] = []

    def build(_: str) -> bool:
        if not added:
            world.build(top, {'unread.txt': 'no review read this\n'}, f'the-{top}')
            added.append(world.here(f'the-{top}'))
        return True

    with pytest.raises(Stopped, match='what the push left is not what was compared'):
        world.merge(*names, repository=Raced(world.checkout, during='push', build=build))

    world.ended()
    assert not world.forge.moves
    # The builder's work is where it put it.
    assert (world.here(f'the-{top}'), world.head(top)) == (added[0], added[0])


def test_a_member_amended_while_the_train_is_stacked_is_not_pushed(world: World) -> None:
    world.add(A)
    world.add(B)
    stood = {name: world.here(f'the-{name}-') for name in (A, B)}
    _moves(world)()
    amended: list[str] = []

    def build(branch: str) -> bool:
        # As the member above it is rebased, so after its own.
        if branch != 'the-b' or amended:
            return False
        place = world.place(A)
        _ = run(place, 'jj', 'workspace', 'update-stale')
        _ = (place / 'a.txt').write_text('no review read this\n')
        _ = run(place, 'jj', 'squash', '-u')
        amended.append(world.here('the-a'))
        return True

    with pytest.raises(Stopped, match='is not the change reviewed'):
        world.merge(A, B, repository=Raced(world.checkout, during='rebase', build=build))

    world.ended()
    assert [world.head(name) for name in (A, B)] == [world.members[name].reported for name in (A, B)]
    # What was never pushed stands here where it stood, but for what its builder has changed.
    assert world.here('the-a') == amended[0]
    assert world.here('the-b-') == stood[B]


@pytest.mark.parametrize('on', ['main@origin', 'the-b'], ids=['begun-again', 'a-fix-on-top'])
def test_a_member_built_on_an_earlier_head_of_a_lower_one_goes_back_to_its_builder(world: World, on: str) -> None:
    """The upper one's branch still holds a file the lower one has taken out since.

    A review read that head of the lower one where its branch began again, and
    the head it lands at holds the same commit where the fix is on top.
    """
    world.add(B, {'dropped.txt': 'taken out by the review\n'})
    world.add(C, on='the-b')
    if on == 'the-b':
        number = world.members[B].number
        world.forge.requests[number] = replace(world.forge.requests[number], comments=())
        place = world.place(B)
        world.build(B, {}, on)
        _ = run(place, 'jj', 'edit', 'the-b')
        (place / 'dropped.txt').unlink()
        _ = run(place, 'jj', 'new')
    else:
        world.build(B, {'b.txt': 'the work of b\n'}, on)
    world.push(B)
    world.report(B)
    lower = world.members[B]

    with pytest.raises(Stopped, match=f'a commit of #{lower.number} that is not the head it lands at') as stopped:
        world.merge(B, C)

    assert 'goes back to the agent that opened it' in str(stopped.value) and 'takes it up again' not in str(
        stopped.value
    )
    world.ended()
    assert [world.head(name) for name in (B, C)] == [world.members[name].reported for name in (B, C)]
    # The lower one lands by itself.
    world.merge(B)
    world.ended(B)


def test_a_commit_put_under_the_lower_ones_in_a_members_branch_is_refused(world: World) -> None:
    """It is neither the member's own nor the lower one's, and rebasing the member's own would drop it unsaid."""
    world.add(B)
    world.add(C, on='the-b')
    place = world.place(C)
    _ = run(place, 'jj', 'new', '--insert-before', 'the-b', '-m', 'under both')
    _ = (place / 'under.txt').write_text('no review read this\n')
    _ = run(place, 'jj', 'new', 'the-c')
    world.push(C)
    pushed = world.head(C)

    with pytest.raises(Refused, match='someone else moved the branch'):
        world.merge(B, C)

    assert world.head(C) == pushed


def test_a_member_whose_lower_one_was_moved_goes_back_onto_the_commit_its_builder_had_it_on(world: World) -> None:
    _three(world)

    def build() -> None:
        world.build(B, {'more.txt': 'the next round\n'}, 'the-b')
        world.push(B)

    world.forge.in_wait = build

    with pytest.raises(Stopped, match='someone else moved the branch'):
        world.merge(A, B, C)

    assert world.forge.remote is not None
    under = run(world.forge.remote.bare, 'git', 'rev-parse', 'the-c~1').strip()
    assert under == world.members[B].reported
    world.alone(A)


def test_the_members_a_stop_kept_from_being_read_are_put_back_as_well(world: World) -> None:
    """A killed run left them stacked, and the next one stops at the first of them."""
    _three(world)
    _killed(world, A, B, C)
    world.build(A, {'more.txt': 'the next round\n'}, 'the-a')

    with pytest.raises(Stopped, match='holds another change'):
        world.merge(A, B, C)

    world.alone(B)
    world.alone(C, 'the-b')
    assert not {world.head(B), world.head(C)} & set(world.forge.cancelled)


@pytest.mark.parametrize('lower_lands', [False, True])
def test_a_member_left_out_stands_on_the_lower_one_where_that_is_now(world: World, lower_lands: bool) -> None:
    """The change of the lower one then has one version here, which its builder can go on with."""
    world.add(A, {'shared.txt': 'as a has it\n'})
    world.add(B, {} if lower_lands else {'shared.txt': 'as b has it\n'})
    world.add(C, {'shared.txt': 'as c has it\n'} if lower_lands else {}, on='the-b')
    _moves(world)()
    order, said = ((B, A, C), 'conflicts with') if lower_lands else ((A, B, C), 'is built on #4901, which is left out')
    b = run(world.checkout, 'jj', 'log', '-r', 'the-b', '--no-graph', '-T', 'change_id')

    with pytest.raises(Stopped, match=said):
        world.merge(*order)

    world.ended(*((B, A) if lower_lands else (A,)))
    # A change with two versions is named by neither its id nor this.
    assert world.here('the-c-') == world.here(f'change_id({b})')


def test_the_branch_of_a_pull_request_its_builder_goes_on_with_in_the_wait_is_left_as_it_is(world: World) -> None:
    world.add(A)
    _moves(world)()
    grown: list[str] = []

    def build() -> None:
        world.build(A, {'more.txt': 'the next round\n'}, 'the-a')
        world.push(A)
        grown.append(world.here('the-a'))

    world.forge.in_wait = build

    with pytest.raises(Stopped, match='someone else moved the branch'):
        world.merge(A)

    world.ended()
    assert (world.here('the-a'), world.head(A)) == (grown[0], grown[0])
    # The ready record stands for the head that was reviewed, and for no other.
    with pytest.raises(Refused, match='someone else moved the branch'):
        world.merge(A)


def _ready(world: World, name: str) -> list[ready.Ready]:
    issue = world.members[name].issue
    return [found for comment in world.forge.comments(issue) if (found := ready.parse(issue, comment)) is not None]


def test_a_landing_run_again_posts_no_second_ready_record_that_says_the_same(world: World) -> None:
    world.add(A)
    world.add(B, on='the-a')
    a, b = world.members[A], world.members[B]
    world.forge.reports = [RED]
    for _ in range(2):
        with pytest.raises(Stopped, match='required checks'):
            world.merge(A, B)
    assert _ready(world, A) == [ready.Ready(SESSION, a.number, a.reported)]
    assert _ready(world, B) == [ready.Ready(SESSION, b.number, b.reported, start=a.reported)]

    # One whose word is another is another record, and the one that counts.
    a.word, a.past = 'go past it', RED_PREVIEW.name
    world.forge.reports = [PASSED]
    world.merge(A, B)

    assert len(_ready(world, A)) == 2 and len(_ready(world, B)) == 1
    world.ended(A, B)


@pytest.mark.parametrize('how', ['a-later-record', 'a-record-that-does-not-read', 'another-holder'])
def test_a_member_whose_ready_record_is_void_as_main_is_to_move_does_not_land(world: World, how: str) -> None:
    world.add(A)
    a = world.members[A]
    posted = {
        'a-later-record': ready.Ready(ELSEWHERE, a.number, a.reported).render(),
        'a-record-that-does-not-read': f'{ready.HEADING}\n\nno block',
        'another-holder': world.forge.comments(a.issue)[0].body.replace(SESSION, ELSEWHERE),
    }[how]
    world.forge.in_wait = lambda: world.forge.comment(a.issue, posted)

    with pytest.raises(Stopped, match=f'#{a.issue}'):
        world.merge(A)

    assert not world.forge.moves
    world.ended()


def test_a_head_pushed_as_main_moves_does_not_land_and_the_issue_says_so(world: World) -> None:
    """The change that was reviewed lands, and its pull request stays open under its dispatch.

    The answer to the comment that says so is lost, and the comment is not made again.
    """
    world.add(A)
    world.add(B)
    a = world.members[A]
    reviewed: list[str] = []

    def build() -> None:
        reviewed.append(world.head(A))
        world.build(A, {'more.txt': 'the next round\n'}, 'the-a')
        world.push(A)
        world.forge.after_write = lose

    def lose(_what: str) -> None:
        world.forge.after_write = None
        raise ForgeError('no answer')

    world.forge.before_merge = build

    with pytest.raises(Stopped, match='stays open') as stopped:
        world.merge(A, B)

    assert world.main() == [A, B]
    remote = world.forge.remote
    assert remote is not None
    assert 'more.txt' not in run(remote.bare, 'git', 'ls-tree', '--name-only', 'main').split()
    assert world.head(A) in str(stopped.value)
    [said] = [c.body for c in world.forge.comments(a.issue) if 'have not landed' in c.body]
    assert reviewed[0] in said and world.head(A) in said
    assert not world.forge.carried
    # The other member has merged, and is closed out by itself.
    world.merge(B)
    world.ended(B)


@pytest.mark.parametrize(
    ('change', 'said'),
    [
        ({'state': 'CLOSED'}, 'closed without a merge'),
        ({'draft': True}, 'is a draft'),
        ({'into': 'the-b'}, 'asks to merge into the-b'),
    ],
    ids=['closed', 'draft', 'another-base'],
)
def test_a_member_withdrawn_in_the_wait_lands_nothing(world: World, change: dict[str, Any], said: str) -> None:
    world.add(A)
    world.add(B)
    world.forge.in_wait = lambda: world.becomes(A, **change)

    with pytest.raises(Stopped, match=said):
        world.merge(A, B)

    assert not world.forge.moves
    assert world.main() == []


@pytest.mark.parametrize('on', ['main@origin', 'the-a'])
def test_a_member_merged_by_hand_in_the_wait_is_named_and_closed_out_by_the_next_run(world: World, on: str) -> None:
    world.add(A)
    world.add(B, on=on)
    _moves(world)()
    number = world.members[A].number

    def by_hand() -> None:
        remote = world.forge.remote
        assert remote is not None
        pull = world.forge.pull_request(number)
        base = remote.ref('main')
        world.forge.landings[number] = Landing(base, remote.commit('main', 'a.txt', 'the work of a\n'))
        world.forge.requests[number] = replace(pull, state='MERGED')
        _ = run(remote.bare, 'git', 'update-ref', '-d', 'refs/heads/the-a')

    world.forge.in_wait = by_hand

    with pytest.raises(Stopped, match=f'#{number} was merged by another hand') as stopped:
        world.merge(A, B)
    assert f'main holds #{number}' in str(stopped.value)
    world.alone(B)

    world.merge(A, B)
    world.ended(A, B)
    assert world.main() == [A, B]


def test_a_dispatch_claimed_on_a_lower_members_issue_in_the_wait_lands_nothing(world: World) -> None:
    world.add(A)
    world.add(B)
    issue = world.members[A].issue
    front = f'issue: {issue}\ndone: Its slice lands.\nworkspace: b-slice\nrole: builder\nowned: [slice.txt]\n'
    world.forge.in_wait = lambda: world.claim(issue, f'{front}closes: false\nbranch: the-slice\n')

    with pytest.raises(Stopped, match=f'#{issue}'):
        world.merge(A, B)

    world.ended()
    assert not world.forge.moves


def test_a_read_that_fails_right_before_the_move_is_read_again(world: World) -> None:
    _three(world)
    world.forge.in_wait = lambda: world.forge.fail.add('pull-request')

    world.merge(A, B, C)

    world.ended(A, B, C)
    assert (world.forge.fail, world.forge.merges) == (set(), 1)
