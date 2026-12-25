"""`dispatch merge --land`: what the queue at `main` lands, run with the pinned `jj` against `memory_forge`'s git remote.

Each member has an issue, a record, a branch and a review of its own, and
adds a file of its own, so what landed is read off `main`. Time is
`memory_forge.Clock`'s, which only a pause advances, for the runs of the forge
as for the waits of a lander. A second lander has a checkout of its own, and
runs whole inside a pause or a push of the first, so which of the two comes
first is the case's to say. What one pull request does alone is
`test_dispatch_merge`'s.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pinned_tools
import pytest
from memory_forge import BODY, TAKES, RemoteForge, cloned, repositories, run

from kluster.scripts.dispatch import brief, claim, cli, merge, ready, record, train
from kluster.scripts.dispatch.claim import Precondition, Refused
from kluster.scripts.dispatch.forge import Comment, ForgeError, Issue, Milestone, PullRequest
from kluster.scripts.dispatch.merge import Asked, Jj
from kluster.scripts.dispatch.products import Products
from kluster.scripts.dispatch.train import Stopped

PARALLEL = 'Parallel — non-blocking'
SESSION = 'session-of-the-dispatcher'
#: A session that holds nothing here.
ELSEWHERE = 'session-of-another-machine'
RED_PREVIEW = 'preview (k8s-base)'
#: The members, by the name each case gives them.
A, B, C = 'a', 'b', 'c'


@pytest.fixture(scope='module', autouse=True)
def pinned_jj() -> None:
    """The pinned `jj`, refused when missing rather than skipped."""
    pinned_tools.require('jj')


@dataclass
class Member:
    """A pull request ready to land: its issue, its number, its branch, and the head its review read."""

    issue: int
    number: int
    branch: str
    reviewed: str


class Killed(BaseException):
    """The command's process ending where it stands, which no handler of its own runs after."""


@dataclass(frozen=True)
class Hooked(Jj):
    """A checkout that calls `pushed` after a push, and before each fetch and each push the next of its list."""

    pushed: Callable[[str], object] = lambda what: None
    pushing: list[Callable[[], object]] = field(default_factory=list[Callable[[], object]])
    fetching: list[Callable[[], object]] = field(default_factory=list[Callable[[], object]])

    def fetch(self) -> None:
        if self.fetching:
            self.fetching.pop(0)()
        super().fetch()

    def push(self, moves: Mapping[str, tuple[str, str]]) -> None:
        if self.pushing:
            self.pushing.pop(0)()
        super().push(moves)
        self.pushed(f'push {" ".join(moves)}')


@dataclass(frozen=True)
class Otherwise(Jj):
    """A checkout whose git writes a rebuilt commit otherwise: the same tree and message under another id."""

    def rebuild(self, commits: Collection[str], onto: str) -> str | None:
        built = super().rebuild(commits, onto)
        if built is None:
            return None
        headers, _, message = self._git('cat-file', 'commit', built).partition('\n\n')
        path = self.root / '.git' / 'otherwise'
        _ = path.write_text(f'{headers}\nbuilt-by another git\n\n{message}')
        return self._git('hash-object', '-t', 'commit', '-w', str(path)).strip()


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
        self.review(name)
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
        _ = run(place, 'jj', 'bookmark', 'set', '--allow-backwards', self.members[name].branch, '-r', '@')
        _ = run(place, 'jj', 'new')

    def push(self, name: str) -> None:
        _ = run(self.checkout, 'jj', 'git', 'push', '--bookmark', self.members[name].branch)

    def review(self, name: str) -> None:
        """A review reads the member's branch as the forge has it."""
        member = self.members[name]
        member.reviewed = self.head(name)
        review = Comment(f'## Review\n\nReviewed head: `{member.reviewed}`.\n\n**Verdict: approve.**', mine=True)
        held = self.forge.requests[member.number]
        self.forge.requests[member.number] = replace(held, comments=(*held.comments, review))

    def becomes(self, name: str, **change: Any) -> None:
        """The member's pull request, changed on the forge."""
        number = self.members[name].number
        self.forge.requests[number] = replace(self.forge.requests[number], **change)

    def claim(self, issue: int, front: str) -> None:
        path = self.checkout.parent / 'brief.md'
        _ = path.write_text(f'---\n{front}---\n')
        dispatch = claim.Dispatch(brief.read(path.read_bytes()), SESSION)
        _ = claim.claim(self.forge, dispatch, issue, frozenset({'AGENTS.md'}))

    def queue(self, *names: str, word: str | None = None, past: Sequence[str] = ()) -> None:
        for name in names:
            member = self.members[name]
            asked = Asked.of(member.number, member.reviewed, operator_word=word, past=past)
            merge.queue(self.forge, Jj(self.checkout), asked, SESSION)

    def withdraw(self, name: str) -> None:
        self.forge.unlabel_pull(self.members[name].number, 'merge-ready')

    def land(self, repository: Jj | None = None, session: str = SESSION) -> dict[str, str]:
        """Land the queue; why each member that did not land did not, by its name."""
        checkout = repository or Jj(self.checkout)
        out = train.land(self.forge, checkout, session, wait=self.forge.clock.wait(), built=self.built)
        return {name: out[member.number] for name, member in self.members.items() if member.number in out}

    def elsewhere(self, name: str = 'elsewhere') -> Path:
        """A checkout on another machine, which has none of the members' workspaces."""
        assert self.forge.remote is not None
        return cloned(self.forge.remote, name)

    def head(self, name: str) -> str:
        return self.forge.pull_request(self.members[name].number).head

    def queued(self) -> list[str]:
        return [name for name, member in self.members.items() if member.number in self.forge.queue]

    def git(self, *args: str) -> str:
        """What git says in the forge's own repository."""
        assert self.forge.remote is not None
        return run(self.forge.remote.bare, 'git', *args).strip()

    def moves(self) -> int:
        """How many times a lander moved `main`."""
        return len(self.forge.moves.get('main', []))

    def pushes(self, name: str) -> int:
        """How many heads the member's branch has had on the forge, the one its builder pushed among them."""
        return len(self.forge.moves[self.members[name].branch])

    def main(self) -> list[str]:
        """The members whose work is on `main`, the first to land first, each by the one commit that adds its file."""
        landed = self.git('log', '--reverse', '--format=', '--name-only', '--diff-filter=A', 'main').split()
        return [path.removesuffix('.txt') for path in landed if path.removesuffix('.txt') in self.members]

    def ended(self, *names: str, elsewhere: bool = False) -> None:
        """Each member merged, with its dispatch ended and its workspace gone, and every other one is open and live."""
        assert sorted(self.main()) == sorted(names)
        for name, member in self.members.items():
            live = record.dispatches(member.issue, self.forge.comments(member.issue))
            state, issue = self.forge.requests[member.number].state, self.forge.issue(member.issue)
            merged = name in names
            assert (state, bool(live), issue.open) == (('MERGED', False, False) if merged else (state, True, True)), (
                name
            )
            assert self.place(name).exists() is (elsewhere or not merged)
        assert not set(names) & set(self.queued())

    def answers(self, name: str) -> list[str]:
        """The comments that left the member out of the queue."""
        comments = self.forge.comments(self.members[name].issue)
        return [c.body for c in comments if c.body.startswith('**Left out of the queue**')]

    def end_record(self, name: str) -> record.Record:
        issue = self.members[name].issue
        records = [record.parse(issue, comment) for comment in self.forge.comments(issue)]
        [ended] = [read for read in records if read is not None and read.event is record.Event.END]
        return ended


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A repository with an empty queue, and no member yet."""
    remote, checkout = repositories(tmp_path, monkeypatch)
    forge = RemoteForge(remote=remote)
    forge.milestones_[PARALLEL] = Milestone(PARALLEL, open=True, description='Beside the mainline.')
    return World(checkout, forge, Products(tmp_path / 'dispatch'))


def _moves(world: World, path: str = 'base.txt', text: str = 'base.txt once main moved\n') -> Callable[[], str]:
    """Another merge landing on `main`."""
    remote = world.forge.remote
    assert remote is not None
    return lambda: remote.commit('main', path, text)


def _ran(world: World) -> None:
    """The run at each head the forge has now ends."""
    for name in world.members:
        _ = world.head(name)
    world.forge.clock.now += timedelta(seconds=TAKES)


def _red_together(files: frozenset[str]) -> tuple[str, ...]:
    """The members `A` and `B` are green apart and red together."""
    return ('checks',) if {'a.txt', 'b.txt'} <= files else ()


def test_a_train_lands_in_one_move_of_main_whoever_queued_it(world: World) -> None:
    """The last member is built on the second, `main` has moved, and the one that lands holds nothing of them."""
    world.add(A)
    world.add(B)
    world.add(C, on='the-b')
    _ran(world)
    _moves(world)()
    world.queue(A, B, C)
    reviewed = [world.members[name].reviewed for name in (A, B, C)]

    assert not world.land(Jj(world.elsewhere()), ELSEWHERE)

    world.ended(A, B, C, elsewhere=True)
    assert (world.main(), world.moves()) == ([A, B, C], 1)
    landed = world.git('rev-list', '--reverse', '-3', 'main').split()
    said = '--format=%an %ae %ai %cn %ce %ci %B'
    for was, now in zip(reviewed, landed, strict=True):
        # What `jj` tells a change by is kept too, or a workspace on the reviewed commit would not follow it.
        assert world.git('show', '-s', said, was) == world.git('show', '-s', said, now)
        assert _change(world, was) == _change(world, now) != ''


def _change(world: World, commit: str) -> str:
    raw = world.git('cat-file', 'commit', commit).partition('\n\n')[0]
    return next((line for line in raw.splitlines() if line.startswith('change-id ')), '')


def test_of_two_green_apart_and_red_together_the_second_is_left_out(world: World) -> None:
    world.add(A)
    world.add(B)
    _ran(world)
    world.forge.fails = _red_together
    world.queue(A, B)

    out = world.land()

    world.ended(A)
    assert list(out) == [B] and 'checks' in out[B]
    assert not world.queued()
    [answer] = world.answers(B)
    assert 'checks' in answer
    # Its branch holds its own commit alone, on the `main` it failed on.
    assert world.git('rev-parse', 'the-b~1') == world.git('rev-parse', 'main')


def test_of_a_red_train_the_one_red_by_itself_is_found_while_the_front_lands(world: World) -> None:
    """Each other member has a run of its own then, so the rest land in one train and not one by one."""
    for name in (A, B, C, 'd'):
        world.add(name)
    _ran(world)
    _moves(world, 'between.txt')()
    world.forge.fails = lambda files: ('checks',) if {'d.txt', 'between.txt'} <= files else ()
    world.queue(A, B, C, 'd')
    since = world.forge.clock.now

    assert list(world.land()) == ['d']

    world.ended(A, B, C)
    assert world.forge.clock.now - since < timedelta(seconds=4 * TAKES)


def test_a_member_left_out_is_queued_again_by_its_holder(world: World) -> None:
    """Its record says the same, and an answer stands on it, so another is posted; a record nobody answered is not."""
    world.add(A)
    world.forge.fails = lambda files: ('checks',)
    world.queue(A, A)
    issue = world.members[A].issue
    assert len(_ready(world, A)) == 1

    assert list(world.land()) == [A]
    world.forge.fails = lambda files: ()
    world.queue(A)
    _moves(world)()
    assert not world.land()

    world.ended(A)
    assert len(_ready(world, A)) == 2, world.forge.comments(issue)


def _ready(world: World, name: str) -> list[ready.Ready]:
    issue = world.members[name].issue
    return [found for comment in world.forge.comments(issue) if (found := ready.parse(issue, comment)) is not None]


def _stopped_after_each_write(world: World) -> list[str]:
    """Land the queue by runs that each end as the first write they make is made, until one makes none; what was written.

    They are on one machine and the other in turn.
    """
    made: list[str] = []

    def dies(what: str) -> None:
        made.append(what)
        raise Killed

    world.forge.after_write = dies
    machines = [Hooked(world.checkout, pushed=dies), Hooked(world.elsewhere(), pushed=dies)]
    for turn in range(80):
        try:
            _ = world.land(machines[turn % 2], (SESSION, ELSEWHERE)[turn % 2])
        except Killed:
            continue
        return made
    pytest.fail(f'no run was left with nothing to write: {made}')


def test_a_lander_stopped_after_each_of_its_writes_leaves_the_next_one_to_finish(world: World) -> None:
    world.add(A)
    world.add(B)
    world.add(C, on='the-b')
    _ran(world)
    _moves(world)()
    world.queue(A, B, C)

    made = _stopped_after_each_write(world)

    assert (world.main(), world.moves()) == ([A, B, C], 1)
    # A run that is asked to start again is the one write another run may make again, after the cancelling.
    posted = [what for what in made if not what.startswith(('cancel', 'rerun'))]
    assert len(set(posted)) == len(posted)
    assert not world.queued()
    for member in world.members.values():
        assert world.forge.requests[member.number].state == 'MERGED'
        assert not world.forge.issue(member.issue).open


def test_of_two_that_are_red_together_the_second_is_left_out_whichever_write_a_lander_stops_after(world: World) -> None:
    world.add(A)
    world.add(B)
    _ran(world)
    world.forge.fails = _red_together
    world.queue(A, B)

    _ = _stopped_after_each_write(world)

    assert (world.main(), world.queued(), len(world.answers(B))) == ([A], [], 1)


@pytest.mark.parametrize('unreported', [0, 120], ids=['under-way', 'not-reported-yet'])
def test_a_second_lander_watches_the_run_of_the_train_it_finds(world: World, unreported: float) -> None:
    """It starts in the first one's first pause, and pushes over nothing; the first closes nothing out twice."""
    world.add(A)
    world.add(B)
    _ran(world)
    _moves(world)()
    world.queue(A, B)
    world.forge.unreported = unreported
    world.forge.clock.in_pause = [lambda: world.land(Jj(world.elsewhere()), ELSEWHERE)]

    assert not world.land()

    assert (world.main(), world.moves()) == ([A, B], 1)
    assert [world.pushes(name) for name in (A, B)] == [2, 2]
    for name in (A, B):
        assert world.end_record(name).session == ELSEWHERE


def test_a_push_refused_for_one_branch_of_a_train_moves_none(world: World) -> None:
    """Another lander pushes one of the three between this one's reading and its push, and dies."""
    world.add(A)
    world.add(B)
    world.add(C)
    _ran(world)
    _moves(world)()
    world.queue(A, B, C)
    there = world.elsewhere()
    heads: list[tuple[str, str]] = []

    def another() -> None:
        world.withdraw(A)
        world.withdraw(C)
        with pytest.raises(Killed):
            _ = world.land(Hooked(there, pushed=_dies), ELSEWHERE)
        heads.append((world.head(B), world.members[B].reviewed))
        world.queue(A, C)

    def after() -> None:
        assert [world.head(name) for name in (A, C)] == [world.members[name].reviewed for name in (A, C)]
        [(pushed, reviewed)] = heads
        assert world.head(B) == pushed != reviewed

    pushing: list[Callable[[], object]] = [another, after]
    assert not world.land(Hooked(world.checkout, pushing=pushing))

    assert not pushing
    world.ended(A, B, C)


@pytest.mark.parametrize('first', [Jj, Otherwise])
def test_landers_that_build_the_same_queue_otherwise_land_it_once(world: World, first: type[Jj]) -> None:
    """Neither takes the other's train for its own build, and each moves `main` to nothing it did not build."""
    second = Otherwise if first is Jj else Jj
    world.add(A)
    world.add(B)
    _ran(world)
    _moves(world)()
    world.queue(A, B)
    there = world.elsewhere()
    pushed: list[tuple[str, str]] = []

    def starts() -> None:
        pushed.append((world.head(A), world.head(B)))
        assert not world.land(second(there), ELSEWHERE)

    world.forge.clock.in_pause = [starts]

    assert not world.land(first(world.checkout))

    assert (world.main(), world.moves()) == ([A, B], 1)
    assert not world.queued()
    # The second waited the first's run out before it pushed, and landed what it built.
    [(a, b)] = pushed
    assert not {a, b} & set(world.git('rev-list', 'main').split())
    assert world.forge.moves['the-b'][0].at >= world.forge.moves['the-b'][1].at + timedelta(seconds=TAKES)


def test_a_lander_that_read_the_queue_earlier_lands_nothing_that_left_it(world: World) -> None:
    """The two trains differ by a member, and the first lander's green top holds the one that left."""
    world.add(A)
    world.add(B)
    world.add(C)
    _ran(world)
    world.queue(A, B, C)

    def leaves() -> None:
        world.withdraw(B)
        with pytest.raises(Killed):
            _ = world.land(Hooked(world.elsewhere(), pushed=_dies), ELSEWHERE)

    world.forge.clock.in_pause = [leaves]

    assert not world.land()

    world.ended(A, C)
    # B's branch still holds what stood under it in the train it left, which has landed since.
    assert world.git('merge-base', 'the-b', 'main') != world.git('rev-parse', 'the-b')


def _dies(what: str) -> None:
    raise Killed


def _left_standing(world: World) -> None:
    """A lander dies as its train is on the forge."""
    with pytest.raises(Killed):
        _ = world.land(Hooked(world.elsewhere('died'), pushed=_dies), ELSEWHERE)
    for name in world.members:
        _ = world.head(name)


def test_a_train_whose_run_ended_long_ago_lands_with_no_wait(world: World) -> None:
    world.add(A)
    world.add(B)
    _ran(world)
    _moves(world)()
    world.queue(A, B)
    _left_standing(world)
    world.forge.clock.now += timedelta(hours=1)
    since = world.forge.clock.now

    assert not world.land()

    world.ended(A, B)
    assert world.forge.clock.now == since
    assert [world.pushes(name) for name in (A, B)] == [2, 2]


def test_the_wait_for_a_run_counts_from_the_push_and_not_from_when_a_lander_started(world: World) -> None:
    """Nothing is ever reported at the member's head, and a lander that was stopped has waited out most of that already."""
    world.forge.runs_at_all = False
    world.add(A)
    _ = world.head(A)
    pushed = world.forge.clock.now
    world.queue(A)
    wait = world.forge.clock.wait()
    world.forge.clock.now += timedelta(seconds=wait.round - 2 * wait.poll)

    with pytest.raises(Stopped, match='run them again on the forge'):
        _ = world.land()

    assert world.forge.clock.now - pushed <= timedelta(seconds=wait.round + wait.poll)
    assert (world.queued(), world.moves()) == ([A], 0)


def test_a_member_whose_run_was_cancelled_is_given_another(world: World) -> None:
    world.add(A)
    _ = world.head(A)
    world.forge.cancel(1)
    world.queue(A)

    assert not world.land()

    world.ended(A)
    assert world.pushes(A) == 1


@pytest.mark.parametrize(
    'change',
    [None, {'draft': True}, {'state': 'CLOSED'}, {'into': 'another'}],
    ids=['off-the-queue', 'a-draft', 'closed', 'into-another-branch'],
)
def test_a_member_withdrawn_as_its_train_waits_does_not_land(world: World, change: dict[str, object] | None) -> None:
    """Its commit stands in the middle of the train, and the member above it lands without it."""
    world.add(A)
    world.add(B)
    world.add(C)
    _ran(world)
    world.queue(A, B, C)
    world.forge.clock.in_pause = [
        lambda: world.withdraw(B) if change is None else world.becomes(B, **change),
    ]

    _ = world.land()

    world.ended(A, C)
    assert len(world.answers(B)) == (0 if change is None else 1)


@pytest.mark.parametrize('how', ['another-session', 'another-holder', 'the-builder-pushed'])
def test_a_member_whose_record_is_void_by_the_end_of_the_wait_is_left_out(world: World, how: str) -> None:
    world.add(A)
    a = world.members[A]
    world.queue(A)

    def voids() -> None:
        if how == 'another-session':
            world.forge.comment(a.issue, ready.Ready(ELSEWHERE, a.number, a.reviewed).render())
        elif how == 'another-holder':
            world.forge.comment(a.issue, world.forge.comments(a.issue)[0].body.replace(SESSION, ELSEWHERE))
        else:
            world.build(A, {'more.txt': 'the next round\n'}, 'the-a')
            world.push(A)

    world.forge.clock.in_pause = [voids]

    assert list(world.land()) == [A]

    assert (world.main(), world.queued(), len(world.answers(A))) == ([], [], 1)


def test_a_ready_record_that_does_not_read_keeps_its_member_waiting_and_no_other(world: World) -> None:
    world.add(A)
    world.add(B)
    world.queue(A, B)
    issue = world.members[A].issue
    world.forge.comment(issue, f'{ready.HEADING}\n\nno block')

    with pytest.raises(Stopped, match=f'#{issue}'):
        _ = world.land()
    world.ended(B)
    assert world.queued() == [A]

    # The holder's next record is the latest, and reads.
    world.queue(A)
    assert not world.land()
    world.ended(A, B)


def test_a_dispatch_record_that_does_not_read_keeps_its_member_waiting_and_no_other(world: World) -> None:
    """Which dispatch opened the pull request is unknown then, and so is whom to tell."""
    world.add(A)
    world.add(B)
    world.queue(A, B)
    world.forge.comment(world.members[A].issue, f'{record.HEADING}\n\nno block')

    with pytest.raises(Stopped, match=f'#{world.members[A].number}'):
        _ = world.land()

    assert (world.main(), world.queued()) == ([B], [A])


def _names_an_issue_there_is_not(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its description is edited, once it is queued, to name an issue the ledger does not have."""
    known = world.forge.issue

    def issue(number: int) -> Issue:
        if number == 9999:
            raise ForgeError('Not Found (HTTP 404)')
        return known(number)

    monkeypatch.setattr(world.forge, 'issue', issue)
    body = world.forge.requests[world.members[A].number].body
    world.becomes(A, body=f'{body}\nRefs Aetf/kluster-ops#9999\n')


def _runs_too_old_to_repeat(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def rerun(run: int) -> None:
        raise ForgeError(f'Unable to retry run {run}, which was created over a month ago (HTTP 403)')

    monkeypatch.setattr(world.forge, 'rerun', rerun)
    head = world.head(A)
    world.forge.cancel(next(run.id for run in world.forge.started if run.head == head))


def _is_built_on_a_commit_nobody_has(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = world.members[A], world.members[B]
    world.forge.comment(a.issue, ready.Ready(SESSION, a.number, a.reviewed, start='0' * 39 + '1', on=b.number).render())


def _conflicts_on_an_issue_that_takes_no_comment(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """It would be left out, and nothing can say so on its issue."""
    comment = world.forge.comment

    def refused(number: int, body: str) -> None:
        if number == world.members[A].issue:
            raise ForgeError('Unable to create comment because issue is locked (HTTP 403)')
        comment(number, body)

    monkeypatch.setattr(world.forge, 'comment', refused)
    _ = _moves(world, 'a.txt', 'as main has it\n')()


def _is_never_read_as_merged(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """`main` holds its head, and the forge goes on giving it as open."""
    read, number = world.forge.pull_request, world.members[A].number

    def pull_request(asked: int) -> PullRequest:
        pull = read(asked)
        return replace(pull, state='OPEN') if asked == number else pull

    monkeypatch.setattr(world.forge, 'pull_request', pull_request)
    run(world.checkout, 'git', 'push', '-q', 'origin', f'{world.members[A].reviewed}:refs/heads/main')


def _is_on_a_branch_that_takes_no_push(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """As one does whose commits change a workflow, where the token that pushes may not."""
    assert world.forge.remote is not None
    hook = world.forge.remote.bare / 'hooks' / 'update'
    hook.parent.mkdir(exist_ok=True)
    _ = hook.write_text(f'#!/bin/sh\n[ "$1" != refs/heads/{world.members[A].branch} ]\n')
    hook.chmod(0o755)
    _ = _moves(world)()


@pytest.mark.parametrize(
    'fails',
    [
        _names_an_issue_there_is_not,
        _runs_too_old_to_repeat,
        _is_built_on_a_commit_nobody_has,
        _conflicts_on_an_issue_that_takes_no_comment,
        _is_never_read_as_merged,
        _is_on_a_branch_that_takes_no_push,
    ],
)
def test_a_member_a_call_goes_on_failing_for_keeps_its_place_and_no_other_waits_for_it(
    world: World, monkeypatch: pytest.MonkeyPatch, fails: Callable[[World, pytest.MonkeyPatch], None]
) -> None:
    world.add(A)
    world.add(B)
    world.add(C)
    world.queue(B, A, C)
    fails(world, monkeypatch)

    with pytest.raises(Stopped, match=f'^#{world.members[A].number}: '):
        _ = world.land()

    assert [name for name in world.main() if name != A] == [B, C]
    assert world.queued() == [A]


def test_a_train_that_leaves_out_what_a_member_is_built_on_is_not_taken_up(world: World) -> None:
    """Somebody rebased the member's own commit onto `main` by hand, and another member stands on it."""
    world.add(A)
    world.add(B)
    world.add(C, on='the-b')
    _ran(world)
    world.queue(C, A)
    repository = Jj(world.checkout)
    a, b, c = (world.members[name] for name in (A, B, C))
    alone = repository.rebuild(repository.own(c.reviewed, b.reviewed), repository.main())
    assert alone is not None
    above = repository.rebuild([a.reviewed], alone)
    assert above is not None
    repository.push({c.branch: (c.reviewed, alone), a.branch: (a.reviewed, above)})
    _ran(world)

    assert list(world.land()) == [C]

    world.ended(A)
    assert world.queued() == [C]


def test_a_member_built_on_one_that_is_not_queued_waits_for_it(world: World) -> None:
    world.add(B)
    world.add(C, on='the-b')
    _ran(world)
    world.queue(C)

    out = world.land()

    assert f'#{world.members[B].number}' in out[C]
    assert (world.main(), world.queued(), world.answers(C)) == ([], [C], [])

    world.queue(B)
    assert not world.land()
    world.ended(B, C)


def test_a_member_built_on_one_that_landed_lands_its_own_commit_alone(world: World) -> None:
    world.add(B, {'shared.txt': 'as b has it\n'})
    world.add(C, {'shared.txt': 'as b has it\nand c\n'}, on='the-b')
    world.queue(B)
    _moves(world)()
    assert not world.land()
    _moves(world, 'between.txt')()
    main = world.git('rev-parse', 'main')
    world.queue(C)

    assert not world.land()

    world.ended(B, C)
    assert world.git('diff', '--name-only', main, 'main').split() == ['c.txt', 'shared.txt']


def _another_round(world: World) -> None:
    """The lower one is built anew after a round of review, and lands so."""
    world.build(B, {'b.txt': 'the work of b, as the review had it\n'}, 'main@origin')
    world.push(B)
    world.review(B)
    world.queue(B)
    assert C not in world.land()


def _closed(world: World) -> None:
    world.becomes(B, state='CLOSED', head=world.head(B))


@pytest.mark.parametrize('goes', [_another_round, _closed])
def test_a_member_whose_lower_one_came_to_something_else_goes_back(world: World, goes: Callable[[World], None]) -> None:
    world.add(B)
    world.add(C, on='the-b')
    _ran(world)
    goes(world)

    with pytest.raises(Refused) as refused:
        world.queue(C)

    assert [r.precondition for r in refused.value.refusals] == [Precondition.HEAD]
    assert not world.queued()


def test_a_member_built_on_an_earlier_head_of_one_in_the_queue_lands_in_no_train_with_it(world: World) -> None:
    """Its review read it on a change that the lower one no longer is."""
    world.add(B)
    world.add(C, on='the-b')
    world.build(B, {'b.txt': 'the work of b, as the review had it\n'}, 'main@origin')
    world.push(B)
    world.review(B)
    _ran(world)
    world.queue(B, C)

    assert list(world.land()) == [C]

    world.ended(B)


def test_a_member_whose_lower_one_was_closed_since_is_left_out(world: World) -> None:
    world.add(B)
    world.add(C, on='the-b')
    _ran(world)
    world.queue(C)
    _closed(world)

    assert list(world.land()) == [C]

    assert (world.main(), len(world.answers(C))) == ([], 1)


def test_a_member_built_on_a_head_no_review_read_is_refused(world: World) -> None:
    """Landed whole, it would land the other's commit too."""
    world.add(B)
    world.build(B, {'b.txt': 'the next round of b\n'}, 'main@origin')
    world.push(B)
    world.add(C, on='the-b')

    with pytest.raises(Refused) as refused:
        world.queue(C)

    assert [r.precondition for r in refused.value.refusals] == [Precondition.HEAD]
    assert 'the-b' in str(refused.value.refusals[0])


def test_a_commit_the_review_of_another_pull_request_cites_is_the_members_own(world: World) -> None:
    """Taken as the head that review read, the first of the two commits would wait for a pull request that never lands it."""
    world.add(A)
    world.add(B)
    first = world.members[B].reviewed
    world.build(B, {'second.txt': 'its second commit\n'}, 'the-b')
    world.push(B)
    world.review(B)
    cites = Comment(f'## Review\n\nReviewed head: `{world.members[A].reviewed}`.\n\n1. As `{first}` has it.', mine=True)
    world.becomes(A, comments=(cites,))
    held = world.forge.requests[world.members[B].number]
    world.becomes(B, comments=held.comments[1:])
    world.queue(B)

    assert not world.land()

    world.ended(B)
    assert world.git('show', 'main:second.txt') == 'its second commit'


def test_a_member_that_conflicts_with_main_is_left_out_with_nothing_of_it_pushed(world: World) -> None:
    world.add(A, {'shared.txt': 'as a has it\n'})
    world.add(B)
    _ran(world)
    world.queue(A, B)
    _moves(world, 'shared.txt', 'as main has it\n')()

    out = world.land()

    world.ended(B)
    assert 'conflicts with `main`' in out[A]
    assert world.head(A) == world.members[A].reviewed


def test_a_member_that_conflicts_with_one_below_it_is_left_out_once_that_has_landed(world: World) -> None:
    """Of the three, the train takes the two that go together."""
    world.add(A, {'shared.txt': 'as a has it\n'})
    world.add(B, {'shared.txt': 'as b has it\n'})
    world.add(C)
    _ran(world)
    world.queue(A, B, C)

    out = world.land()

    world.ended(A, C)
    assert list(out) == [B] and 'conflicts with `main`' in out[B]
    assert world.moves() == 1


def test_a_member_left_out_of_a_train_that_stands_gets_its_reviewed_head_back(world: World) -> None:
    """A dispatch claimed beside its own keeps its issue open, so it may not land, and others' commits are under it."""
    world.add(A)
    world.add(B)
    _ran(world)
    world.queue(A, B)
    _left_standing(world)
    assert world.git('rev-parse', 'the-b~1') == world.head(A)
    issue = world.members[B].issue
    front = f'issue: {issue}\nrole: builder\ndone: Its slice lands.\nowned: [other.txt]\ncloses: false\n'
    world.claim(issue, f'{front}workspace: b-other\nbranch: other\n')

    assert list(world.land()) == [B]

    assert (world.main(), world.queued()) == ([A], [])
    assert world.head(B) == world.members[B].reviewed


def test_a_member_whose_record_goes_past_a_red_preview_lands_by_itself(world: World) -> None:
    world.add(A)
    world.add(B)
    world.add(C)
    _ran(world)
    world.forge.fails = lambda files: (RED_PREVIEW,) if 'b.txt' in files and 'c.txt' not in files else ()
    word = 'The k8s-base preview is red on the provider outage; merge it.'
    world.queue(A)
    world.queue(B, word=word, past=[RED_PREVIEW])
    world.queue(C)

    assert not world.land()

    world.ended(A, B, C)
    assert (world.main(), world.moves()) == ([A, B, C], 3)
    waiver = world.end_record(B).waiver
    assert waiver is not None and waiver.quote == word and RED_PREVIEW in waiver.passed[0]
    assert (world.end_record(A).waiver, world.end_record(C).waiver) == (None, None)


def test_a_word_given_for_the_top_of_a_standing_train_covers_no_member_below_it(world: World) -> None:
    """The holder of the top one queues it again, with a word, once the train is on the forge."""
    world.add(A)
    world.add(B)
    _ran(world)
    _moves(world)()
    world.queue(A, B)
    _left_standing(world)
    world.forge.fails = lambda files: (RED_PREVIEW,) if 'b.txt' in files else ()
    world.queue(B, word='The k8s-base preview is red on the provider outage; merge it.', past=[RED_PREVIEW])

    assert not world.land()

    world.ended(A, B)
    assert world.moves() == 2


def test_a_word_withdrawn_right_before_the_move_licenses_nothing(world: World) -> None:
    """The holder queues it again with no word, between the reading of its checks and the last one of its record."""
    world.add(A)
    _ran(world)
    world.forge.fails = lambda files: (RED_PREVIEW,)
    world.queue(A, word='The k8s-base preview is red on the provider outage; merge it.', past=[RED_PREVIEW])
    fetching: list[Callable[[], object]] = [lambda: None, lambda: world.queue(A)]

    assert list(world.land(Hooked(world.checkout, fetching=fetching))) == [A]

    assert (world.main(), world.queued()) == ([], [])


def test_main_moving_under_a_train_has_it_built_again(world: World) -> None:
    world.add(A)
    world.add(B)
    _ran(world)
    world.queue(A, B)
    world.forge.before_merge = _moves(world)

    assert not world.land()

    world.ended(A, B)
    assert world.git('show', 'main:base.txt') == 'base.txt once main moved'


def test_a_head_pushed_as_main_moves_does_not_land_and_the_issue_says_so(world: World) -> None:
    """The change that was reviewed lands, and its pull request stays open under its dispatch, out of the queue."""
    world.add(A)
    world.add(B)
    _ran(world)
    world.queue(A, B)

    def builds() -> None:
        world.build(A, {'more.txt': 'the next round\n'}, 'the-a')
        world.push(A)

    world.forge.before_merge = builds

    out = world.land()

    assert (world.main(), world.queued()) == ([A, B], [])
    assert world.forge.requests[world.members[A].number].state == 'OPEN'
    assert record.dispatches(world.members[A].issue, world.forge.comments(world.members[A].issue))
    assert 'landed on `main`' in out[A]
    assert len(world.answers(A)) == 1


@pytest.mark.parametrize('call', ['checks-read', 'pull-request'])
def test_a_call_the_forge_fails_once_starts_the_round_again(world: World, call: str) -> None:
    world.add(A)
    world.queue(A)
    world.forge.clock.in_pause = [lambda: world.forge.fail.add(call)]

    assert not world.land()

    world.ended(A)


@pytest.mark.parametrize('ran', [False, True], ids=['their-own-runs', 'the-run-of-a-train'])
def test_a_call_that_fails_now_and_again_in_a_long_wait_costs_a_round_and_no_member(world: World, ran: bool) -> None:
    """The forge answers for ten minutes between the two, so it does not go on failing."""
    world.add(A)
    world.add(B)
    if ran:
        _ran(world)
        _moves(world)()
    world.queue(A, B)
    fails = [lambda: world.forge.fail.add('checks-read')]
    world.forge.clock.in_pause = [*fails, *[lambda: None] * 30, *fails]

    assert not world.land()

    world.ended(A, B)


def test_a_forge_that_goes_on_failing_stops_the_landing_with_the_queue_as_it_is(world: World) -> None:
    world.add(A)
    _ran(world)
    world.queue(A)
    world.forge.blocked = True

    with pytest.raises(Stopped, match='Branch is protected'):
        _ = world.land()

    assert (world.main(), world.queued()) == ([], [A])


@pytest.mark.parametrize('at', ['close #', '"event": "end"', 'unlabel #'])
def test_two_landers_that_close_out_one_landing_both_end_well(world: World, at: str) -> None:
    """The second does the whole close-out as the first has made one write of it, as they do that watched one run."""
    world.add(A)
    _ran(world)
    world.queue(A)
    there = world.elsewhere()

    def another(what: str) -> None:
        if at in what:
            world.forge.after_write = None
            assert not world.land(Jj(there), ELSEWHERE)

    world.forge.after_write = another

    assert not world.land()

    world.ended(A)


def test_a_close_out_owed_for_a_landing_on_another_machine_is_done_with_nothing_else_queued(world: World) -> None:
    world.add(A)
    _ran(world)
    world.queue(A)

    def dies(what: str) -> None:
        if what.startswith('move main'):
            raise Killed

    world.forge.after_write = dies
    with pytest.raises(Killed):
        _ = world.land(Jj(world.elsewhere()), ELSEWHERE)
    world.forge.after_write = None
    assert (world.main(), world.queued()) == ([A], [A])

    assert not world.land()

    world.ended(A)


@pytest.mark.parametrize(
    'argv',
    [
        ['merge'],
        ['merge', '4900', 'a' * 40],
        ['merge', '--queue', '--land'],
        ['merge', '4900', 'a' * 40, '--queue', '--land'],
    ],
)
def test_the_command_line_has_to_say_whether_the_command_waits(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        _ = cli.build_parser().parse_args(argv)


@pytest.mark.parametrize(
    'argv',
    [['merge', '--queue'], ['merge', '4900', '--land'], ['merge', '--land', '--remains', 'the rest']],
    ids=['queue-nothing', 'a-number-without-its-head', 'what-is-said-of-nothing'],
)
def test_what_names_no_pull_request_at_a_head_queues_nothing(argv: list[str]) -> None:
    with pytest.raises(merge.NothingToQueue):
        _ = cli.asked(cli.build_parser().parse_args(argv))
