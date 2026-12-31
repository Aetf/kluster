"""`dispatch land`: what the queue at `main` lands, run with the pinned `jj` against `memory_forge`'s git remote.

Each member has an issue, a record, a branch and a review of its own, and
adds a file of its own, so what landed is read off `main`. Time is
`memory_forge.Clock`'s, which only a pause advances, for the runs of the forge
as for the waits of a lander. A second lander has a checkout of its own, and
runs whole inside a pause or a push of the first, so which of the two comes
first is the case's to say. A bump has a branch and a review alone, and its
commits are by the accounts a case names. What one pull request does alone is
`test_dispatch_merge`'s.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import signal
import sys
from collections.abc import Callable, Collection, Generator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pinned_tools
import process_sessions
import pytest
from memory_forge import BODY, SESSION, TAKES, Clock, Member, World, run

from kluster.lib import workstation
from kluster.scripts.dispatch import claim, cli, ledger, merge, prcheck, ready, record, train
from kluster.scripts.dispatch.forge import ACTIONS, GITHUB, QUEUE, Bucket, Comment, ForgeError, Issue, PullRequest, Wait

#: A session that holds nothing here.
ELSEWHERE = 'session-of-another-machine'
RED_PREVIEW = 'preview (k8s-base)'
#: The members, by the name each case gives them.
A, B, C = 'a', 'b', 'c'
#: The bot whose pull requests are bumps, and a session's own account.
BOT = 'renovate[bot]'
SOMEBODY = 'somebody'
#: An issue no member has, and the number of none.
BYSTANDER, NO_ISSUE = 990, 991
#: The pause between two readings, in seconds, where a landing goes round whole at each: a third of the time for which
#: it has a call go on failing, which then ends where it does with a shorter pause.
SELDOM = Wait.head / 3


@pytest.fixture(scope='module', autouse=True)
def pinned_jj() -> None:
    """The pinned `jj`, refused when missing rather than skipped."""
    pinned_tools.require('jj')


class Killed(BaseException):
    """The command's process ending where it stands, which no handler of its own runs after."""


@dataclass(frozen=True)
class Hooked(merge.Jj):
    """A checkout that calls `pushed` after a push, and the next of its list before each fetch and push and after `main`."""

    pushed: Callable[[str], object] = lambda what: None
    pushing: list[Callable[[], object]] = field(default_factory=list[Callable[[], object]])
    fetching: list[Callable[[], object]] = field(default_factory=list[Callable[[], object]])
    read: list[Callable[[], object]] = field(default_factory=list[Callable[[], object]])

    def main(self) -> str:
        main = super().main()
        if self.read:
            self.read.pop(0)()
        return main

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
class Otherwise(merge.Jj):
    """A checkout whose git writes a rebuilt commit otherwise: the same tree and message under another id."""

    def rebuild(self, commits: Collection[str], onto: str) -> str | None:
        built = super().rebuild(commits, onto)
        if built is None:
            return None
        headers, _, message = self._git('cat-file', 'commit', built).partition('\n\n')
        path = self.root / '.git' / 'otherwise'
        _ = path.write_text(f'{headers}\nbuilt-by another git\n\n{message}')
        return self._git('hash-object', '-t', 'commit', '-w', str(path)).strip()


@dataclass(frozen=True)
class OtherwiseHooked(Hooked, Otherwise):
    """A checkout of both kinds."""


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A repository with an empty queue, and no member yet."""
    return World.made(tmp_path, monkeypatch)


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

    assert not world.land(merge.Jj(world.elsewhere()), ELSEWHERE)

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


def test_a_landing_given_a_pull_request_that_has_left_the_queue_says_that_it_did_not_land(world: World) -> None:
    """Another landing leaves it out while this one waits for its turn."""
    world.add(A)
    world.forge.fails = lambda files: ('checks',)
    _ran(world)
    world.queue(A)
    assert A in world.land()

    assert A in world.land(asked=A)


def test_a_landing_that_finds_nothing_queued_says_so_once(world: World, caplog: pytest.LogCaptureFixture) -> None:
    """It reads the queue again once the deploy that it finds under way has ended."""
    world.add(A)
    world.forge.deploying = TAKES
    world.forge.merge_by_hand(world.members[A].number)
    since = world.forge.clock.now

    with caplog.at_level(logging.INFO):
        assert not world.land()

    assert world.forge.clock.now - since >= timedelta(seconds=TAKES)
    assert [said.message for said in caplog.records].count(train.EMPTY) == 1


@pytest.mark.parametrize('unreported', [0, 120], ids=['under-way', 'not-reported-yet'])
def test_a_second_lander_watches_the_run_of_the_train_it_finds(world: World, unreported: float) -> None:
    """It starts in the first one's first pause, and pushes over nothing; the first closes nothing out twice."""
    world.add(A)
    world.add(B)
    _ran(world)
    _moves(world)()
    world.queue(A, B)
    world.forge.unreported = unreported
    world.forge.clock.in_pause = [lambda: world.land(merge.Jj(world.elsewhere()), ELSEWHERE)]

    assert not world.land()

    assert (world.main(), world.moves()) == ([A, B], 1)
    assert [world.pushes(name) for name in (A, B)] == [2, 2]
    for name in (A, B):
        assert world.end_record(name).session == ELSEWHERE


def _land_by(world: World, rules: Mapping[str, str]) -> dict[int, str]:
    """Land the queue by `rules`, as a process that loaded them does."""
    checkout, wait = merge.Jj(world.checkout), world.forge.clock.wait()
    return train.land(world.forge, checkout, SESSION, wait=wait, built=world.built, rules=rules)


def _rule(world: World, text: str) -> dict[str, str]:
    """`main` gets a module of the lander that reads `text`; the rules it has then."""
    remote = world.forge.remote
    assert remote is not None
    path = f'{merge.PACKAGE}/train.py'
    (remote.other / path).parent.mkdir(parents=True, exist_ok=True)
    moved = remote.commit('main', path, text)
    checkout = merge.Jj(world.checkout)
    checkout.fetch()
    return checkout.rules(moved)


def _would_be_left_out(world: World, name: str) -> None:
    """The rules this process runs refuse the member from here on."""
    world.becomes(name, body='a description of no form')


def test_a_lander_that_landed_another_lander_judges_nothing_more_by_its_own_rules(world: World) -> None:
    """`B` is queued as `A` lands, which is the pull request that changes the rules."""
    rules = _rule(world, 'the rules\n')
    world.add(A, {f'{merge.PACKAGE}/train.py': 'other rules\n'})
    world.add(B)
    _ran(world)
    world.queue(A)
    world.forge.before_merge = lambda: world.queue(B)

    with pytest.raises(train.Stopped, match=r'train\.py'):
        _ = _land_by(world, rules)

    world.ended(A)
    assert (world.queued(), world.answers(B)) == ([B], [])


def test_a_lander_judges_nothing_once_main_has_other_rules_by_the_end_of_a_wait(world: World) -> None:
    rules = _rule(world, 'the rules\n')
    world.add(A)
    _ran(world)
    _ = _moves(world)()
    world.queue(A)

    def another_lands() -> None:
        _ = _rule(world, 'other rules\n')
        _would_be_left_out(world, A)

    world.forge.clock.in_pause = [another_lands]

    with pytest.raises(train.Stopped):
        _ = _land_by(world, rules)

    assert (world.main(), world.queued(), world.answers(A)) == ([], [A], [])


def test_a_command_run_from_a_checkout_behind_main_takes_nothing_out_and_its_last_line_says_what_to_do(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A close-out that it cannot do is owed as well, and is said before that."""
    world.add(A)
    world.add(B)
    world.queue(A)
    _would_be_left_out(world, A)
    world.forge.merge_by_hand(world.members[B].number)
    world.forge.label_pull(world.members[B].number, 'merge-ready')
    _ = _rule(world, 'newer rules than the ones this process loaded\n')
    monkeypatch.setattr(cli, 'Gh', lambda: world.forge)
    monkeypatch.setattr(workstation, 'repo_root', lambda: world.checkout)
    monkeypatch.setenv(cli.SESSION, SESSION)

    assert cli.main(['land']) == cli.REFUSED

    assert (world.queued(), world.answers(A), world.pushes(A)) == ([A, B], [], 1)
    *said, last = caplog.records[-1].getMessage().splitlines()
    assert f'#{world.members[B].number}' in said[-1]
    assert 'Bring this checkout to `main`' in last


def test_a_lander_goes_on_while_main_has_the_rules_it_loaded_whatever_else_moved(world: World) -> None:
    remote, here = world.forge.remote, Path(merge.__file__).parents[4]
    assert remote is not None
    _ = shutil.copytree(
        here / merge.PACKAGE, remote.other / merge.PACKAGE, ignore=shutil.ignore_patterns('__pycache__')
    )
    for path in merge.BESIDE:
        (remote.other / path).parent.mkdir(parents=True, exist_ok=True)
        _ = shutil.copyfile(here / path, remote.other / path)
    _ = run(remote.other, 'git', 'add', '-A')
    _ = remote.commit('main', 'src/kluster/main.py', 'no landing judges by this\n')
    world.add(A)
    _ran(world)
    world.queue(A)

    assert not _land_by(world, merge.rules())

    world.ended(A)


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


@pytest.mark.parametrize('first', [merge.Jj, Otherwise])
def test_landers_that_build_the_same_queue_otherwise_land_it_once(world: World, first: type[merge.Jj]) -> None:
    """Neither takes the other's train for its own build, and each moves `main` to nothing it did not build."""
    second = Otherwise if first is merge.Jj else merge.Jj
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
    world.forge.clock.poll = SELDOM

    assert not world.land(first(world.checkout))

    assert (world.main(), world.moves()) == ([A, B], 1)
    assert not world.queued()
    # The second waited the first's run out before it pushed, and landed what it built.
    [(a, b)] = pushed
    assert not {a, b} & set(world.git('rev-list', 'main').split())
    assert world.forge.moves['the-b'][0].at >= world.forge.moves['the-b'][1].at + timedelta(seconds=TAKES)


def _withdrawn(world: World) -> None:
    world.withdraw(C)


def _blocked(world: World) -> None:
    world.forge.add(BYSTANDER, 'area/ops', 'kind/task')
    world.forge.link(BYSTANDER, world.members[C].issue)


def _outrun(world: World) -> None:
    """`main` moves, so the train that is watched lands no more, and another is pushed."""
    _ = _moves(world, 'between.txt')()


@pytest.mark.parametrize('happens', [_withdrawn, _blocked, _outrun])
def test_a_landing_that_watches_a_train_built_otherwise_acts_at_once_on_what_happens_meanwhile(
    world: World, happens: Callable[[World], None]
) -> None:
    """The other lander has died, so nothing but the end of its run would end a wait for that alone."""
    for name in (A, B, C):
        world.add(name)
    _ran(world)
    _moves(world)()
    world.queue(A, B)
    with pytest.raises(Killed):
        _ = world.land(OtherwiseHooked(world.elsewhere(), pushed=_dies), ELSEWHERE)
    watched = world.head(B)
    world.queue(C)
    acted: list[bool] = []

    def next_pause() -> None:
        acted.append(world.head(B) != watched)

    world.forge.clock.in_pause = [lambda: happens(world), next_pause]

    out = world.land(asked=C)

    if happens is _outrun:
        assert acted == [True] and not out
    else:
        # The landing has ended with the pause in which it happened.
        assert list(out) == [C] and not acted
        assert (world.head(B), world.moves()) == (watched, 0)


def test_a_landing_from_a_workspace_that_is_no_worktree_lands_on_the_main_that_moved(world: World) -> None:
    """A fetch there leaves git's own `refs/remotes` as they were, and a lander that goes by them never lands."""
    world.add(A)
    world.add(B)
    _ran(world)
    world.queue(A, B)
    _moves(world)()
    _ = run(world.checkout, 'jj', 'workspace', 'add', '--no-colocate', '-r', 'main', str(world.place('here')))
    # A round fetches once, or twice where it moves `main`, and one that is refused the move pauses for nothing.
    rounds: list[Callable[[], object]] = [*[lambda: None] * 8, lambda: pytest.fail('it goes round without end')]

    assert not world.land(Hooked(world.place('here'), fetching=rounds))

    world.ended(A, B)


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

    with pytest.raises(train.Stopped, match='run them again on the forge'):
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
            taken = world.forge.comments(a.issue)[0].body.replace(SESSION, ELSEWHERE)
            world.forge.comment(a.issue, record.Record(record.Event.END, SESSION).render())
            world.forge.comment(a.issue, taken)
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

    with pytest.raises(train.Stopped, match=f'#{issue}'):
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

    with pytest.raises(train.Stopped, match=f'#{world.members[A].number}'):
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
    tell = world.forge.tell

    def refused(repository: str, number: int, body: str) -> str:
        if number == world.members[A].issue:
            raise ForgeError('Unable to create comment because issue is locked (HTTP 403)')
        return tell(repository, number, body)

    monkeypatch.setattr(world.forge, 'tell', refused)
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
    world.forge.clock.poll = SELDOM
    fails(world, monkeypatch)

    with pytest.raises(train.Stopped, match=f'^#{world.members[A].number}: '):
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
    repository = merge.Jj(world.checkout)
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


def test_a_member_queued_again_as_the_one_below_it_lands_is_judged_by_the_main_that_its_record_stands_on(
    world: World,
) -> None:
    """The landing has fetched by then, and reads the new record, which names no lower one any longer.

    Its head was rebased off the lower one before, by its own commit alone.
    """
    world.add(B)
    world.add(C, on='the-b')
    _ran(world)
    world.queue(C)
    repository, c = merge.Jj(world.checkout), world.members[C]
    alone = repository.rebuild(repository.own(c.reviewed, world.members[B].reviewed), repository.main())
    assert alone is not None
    repository.push({c.branch: (c.reviewed, alone)})
    _ran(world)

    def lands() -> None:
        world.forge.fast_forward(world.head(B))
        world.queue(C)

    assert not world.land(Hooked(world.checkout, read=[lands]))

    assert (world.main(), world.queued(), world.answers(C)) == ([B, C], [], [])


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

    with pytest.raises(claim.Refused) as refused:
        world.queue(C)

    assert [r.precondition for r in refused.value.refusals] == [claim.Precondition.HEAD]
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

    with pytest.raises(claim.Refused) as refused:
        world.queue(C)

    assert [r.precondition for r in refused.value.refusals] == [claim.Precondition.HEAD]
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
    world.forge.clock.poll = SELDOM
    world.forge.blocked = True

    with pytest.raises(train.Stopped, match='Branch is protected'):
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
            assert not world.land(merge.Jj(there), ELSEWHERE)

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
        _ = world.land(merge.Jj(world.elsewhere()), ELSEWHERE)
    world.forge.after_write = None
    assert (world.main(), world.queued()) == ([A], [A])

    assert not world.land()

    world.ended(A)


@pytest.mark.parametrize(
    'argv',
    [
        ['merge'],
        ['merge', '--queue'],
        ['merge', '--land'],
        ['merge', '--land', '--remains', 'the rest'],
        ['merge', '4900', '--queue'],
        ['merge', '4900', '--land'],
        ['merge', '4900', 'a' * 40],
        ['merge', '--queue', '--land'],
        ['merge', '4900', 'a' * 40, '--queue', '--land'],
    ],
)
def test_dispatch_merge_requires_pr_head_and_one_mode(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        _ = cli.build_parser().parse_args(argv)


def test_dispatch_land_cli_lands_queue_and_takes_over_named_pull_request_without_queueing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.add(A)
    world.add(B)
    _ran(world)
    _moves(world)()
    world.queue(A)
    world.forge.before_merge = lambda: world.queue(B)
    monkeypatch.setattr(cli, 'Gh', lambda: world.forge)
    monkeypatch.setattr(workstation, 'repo_root', lambda: world.checkout)
    monkeypatch.setattr(cli.products, 'Products', lambda: world.built)
    monkeypatch.setattr(cli.merge, 'rules', dict[str, str])
    monkeypatch.setattr(train, 'Wait', world.forge.clock.wait)
    monkeypatch.delenv(cli.SESSION, raising=False)

    assert cli.main(['land']) == cli.REFUSED

    monkeypatch.setenv(cli.SESSION, ELSEWHERE)
    ready_before = [c.body for c in world.forge.comments(world.members[A].issue) if c.body.startswith(ready.HEADING)]

    assert cli.main(['land', str(world.members[A].number)]) == cli.DONE

    world.ended(A)
    assert world.end_record(A).session == ELSEWHERE
    assert world.queued() == [B] and world.pushes(B) == 1
    assert [
        c.body for c in world.forge.comments(world.members[A].issue) if c.body.startswith(ready.HEADING)
    ] == ready_before

    world.forge.before_merge = None
    assert cli.main(['land']) == cli.DONE

    world.ended(A, B)
    assert world.end_record(B).session == ELSEWHERE


@pytest.mark.parametrize('outcome', ['unqueued', 'held', 'left-out'])
def test_dispatch_land_cli_refuses_named_pull_request_when_unqueued_held_or_left_out(
    world: World, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    world.add(A)
    if outcome == 'held':
        _ran(world)
        world.forge.add(BYSTANDER, 'area/ops', 'kind/task')
        world.forge.link(BYSTANDER, world.members[A].issue)
        world.queue(A)
    elif outcome == 'left-out':
        world.forge.fails = lambda files: ('checks',) if 'a.txt' in files else ()
        _ran(world)
        world.queue(A)
    monkeypatch.setattr(cli, 'Gh', lambda: world.forge)
    monkeypatch.setattr(workstation, 'repo_root', lambda: world.checkout)
    monkeypatch.setattr(cli.products, 'Products', lambda: world.built)
    monkeypatch.setattr(cli.merge, 'rules', dict[str, str])
    monkeypatch.setattr(train, 'Wait', world.forge.clock.wait)
    monkeypatch.setenv(cli.SESSION, ELSEWHERE)
    ready_before = [c.body for c in world.forge.comments(world.members[A].issue) if c.body.startswith(ready.HEADING)]

    assert cli.main(['land', str(world.members[A].number)]) == cli.REFUSED

    world.ended()
    assert [
        c.body for c in world.forge.comments(world.members[A].issue) if c.body.startswith(ready.HEADING)
    ] == ready_before
    assert world.queued() == ([A] if outcome == 'held' else [])


def _commits(world: World, name: str, author: str, committer: str, path: str, text: str, *, anew: bool = False) -> None:
    """A commit put on the bump's branch on the forge, which is begun again on `main` with `anew`."""
    remote, branch = world.forge.remote, world.members[name].branch
    assert remote is not None
    _ = run(remote.other, 'git', 'fetch', '-q', 'origin')
    _ = run(remote.other, 'git', 'checkout', '-q', '-B', branch, f'origin/{"main" if anew else branch}')
    _ = (remote.other / path).write_text(text)
    _ = run(remote.other, 'git', 'add', '--', path)
    by = ('env', f'GIT_AUTHOR_NAME={author}', f'GIT_COMMITTER_NAME={committer}')
    _ = run(remote.other, *by, 'git', 'commit', '-q', '-m', f'chore(deps): update {path}')
    _ = run(remote.other, 'git', 'push', '-q', '-f', 'origin', f'HEAD:{branch}')


def _bump(world: World, name: str, *more: tuple[str, str], body: str = 'release notes', first: str = GITHUB) -> None:
    """A reviewed bump that adds `<name>.txt`, committed by `first`, with a commit after it by each pair of `more`."""
    number, branch = 5900 + len(world.members), f'renovate/{name}'
    world.members[name] = Member(NO_ISSUE, number, branch, '')
    _commits(world, name, BOT, first, f'{name}.txt', 'v1\n', anew=True)
    for place, (author, committer) in enumerate(more):
        _commits(world, name, author, committer, f'more-{place}.md', 'more\n')
    world.forge.requests[number] = PullRequest(
        number, f'the {name}', body, 'OPEN', branch, '', '', (), mine=False, author=BOT
    )
    world.review(name)


def _posted(world: World, name: str) -> list[str]:
    """What this account said on the bump after its review."""
    return [c.body for c in world.forge.requests[world.members[name].number].comments[1:] if c.mine]


def test_a_bump_lands_in_a_train_with_its_own_message_and_nothing_of_it_on_the_ledger(world: World) -> None:
    """Nothing reads its description, which names issues; and what a workflow committed onto it lands with it."""
    world.add(A)
    world.forge.add(BYSTANDER, 'area/ops', 'kind/task', ledger.CLAIMED)
    _bump(world, B, (ACTIONS, ACTIONS), body=f'Closes Aetf/kluster-ops#{BYSTANDER}\nRefs Aetf/kluster-ops#{NO_ISSUE}')
    _ran(world)
    _moves(world)()
    world.queue(A, B)

    assert not world.land(merge.Jj(world.elsewhere()), ELSEWHERE)

    assert (world.main(), world.moves(), world.queued()) == ([A, B], 1, [])
    assert world.git('log', '-2', '--reverse', '--format=%an|%cn|%s', 'main').splitlines() == [
        f'{BOT}|{GITHUB}|chore(deps): update b.txt',
        f'{ACTIONS}|{ACTIONS}|chore(deps): update more-0.md',
    ]
    assert (world.forge.issue(BYSTANDER).open, world.forge.comments(BYSTANDER)) == (True, [])
    assert not world.forge.issue(world.members[A].issue).open


def _reviewed(world: World) -> None:
    _bump(world, A)


def _with_a_commit(world: World) -> None:
    """Made in the forge's own editor, which commits it for its author."""
    _bump(world, A, (SOMEBODY, GITHUB))


def _amended(world: World) -> None:
    """Which keeps the author."""
    _bump(world, A, first=SOMEBODY)


def _by_another(world: World) -> None:
    """The review of the bump is by an account that is not the one `gh` runs as."""
    _bump(world, A)
    number = world.members[A].number
    [review] = world.forge.requests[number].comments
    world.becomes(A, comments=(replace(review, mine=False),))


def _newer(world: World) -> None:
    """The bot puts a newer version on the branch after the review."""
    _bump(world, A)
    _commits(world, A, BOT, GITHUB, 'a.txt', 'v2\n', anew=True)


def _newer_and_unread(world: World) -> None:
    """The review names the newer version as the one it did not read."""
    _newer(world)
    read, newer = world.members[A].reviewed, world.head(A)
    world.becomes(A, comments=(Comment(f'## Review\n\nReviewed head: `{read}`, and not {newer}.', mine=True),))
    world.members[A].reviewed = newer


@pytest.mark.parametrize(
    ('made', 'asked', 'why'),
    [
        (_with_a_commit, {}, claim.Precondition.BUMP),
        (_amended, {}, claim.Precondition.BUMP),
        (_reviewed, {'word': 'Go past it.', 'past': [RED_PREVIEW]}, claim.Precondition.BUMP),
        (_by_another, {}, claim.Precondition.REVIEW),
        (_newer, {}, claim.Precondition.HEAD),
        (_newer_and_unread, {}, claim.Precondition.REVIEW),
    ],
    ids=[
        'a-commit-of-somebody',
        'amended-by-somebody',
        'with-a-word',
        'reviewed-by-another',
        'a-newer-version',
        'a-version-the-review-says-is-unread',
    ],
)
def test_what_is_no_reviewed_bump_is_not_queued_as_one(
    world: World, made: Callable[[World], None], asked: dict[str, Any], why: claim.Precondition
) -> None:
    made(world)

    with pytest.raises(claim.Refused) as refused:
        world.queue(A, **asked)

    assert [r.precondition for r in refused.value.refusals] == [why]
    assert (_posted(world, A), world.queued()) == ([], [])


def test_a_pull_request_of_another_app_is_no_bump(world: World) -> None:
    _bump(world, A)
    world.becomes(A, author='another[bot]')

    with pytest.raises(prcheck.PullUnreadable):
        world.queue(A)

    assert (_posted(world, A), world.queued()) == ([], [])


def test_a_bump_is_closed_out_as_one_though_an_ended_dispatch_names_its_branch(world: World) -> None:
    """Renovate names the branch of each version alike, and an issue that such a dispatch left open is claimed anew.

    The bump is made on a `main` that the checkout fetches as it is queued, whose commits are none of the bump's.
    """
    _moves(world)()
    _bump(world, A)
    world.forge.add(BYSTANDER, 'area/ops', 'kind/task')
    front = f'issue: {BYSTANDER}\nrole: builder\ndone: It lands.\nowned: [other.md]\ncloses: false\n'
    earlier = record.Name('b-earlier', world.members[A].branch)
    world.claim(BYSTANDER, f'{front}workspace: {earlier.workspace}\nbranch: {earlier.branch}\n')
    ended = record.Record(event=record.Event.END, session=SESSION, ends=(earlier,))
    world.forge.comment(BYSTANDER, ended.render())
    world.forge.relabel(BYSTANDER, remove=[ledger.CLAIMED])
    world.claim(BYSTANDER, f'{front}workspace: b-now\nbranch: now\n')
    _ran(world)
    world.queue(A)

    assert not world.land()

    assert (world.main(), world.queued()) == ([A], [])


def test_a_newer_version_does_not_land_by_the_record_of_an_older_one(world: World) -> None:
    """Though a session has read it, and found it is not to land."""
    _bump(world, A)
    world.queue(A)
    _commits(world, A, BOT, GITHUB, 'a.txt', 'v2\n', anew=True)
    world.review(A)
    _ran(world)

    assert list(world.land()) == [A]

    assert (world.main(), world.queued()) == ([], [])
    assert _posted(world, A)[-1].startswith('**Left out of the queue**')

    world.queue(A)
    assert not world.land()
    assert world.git('show', 'main:a.txt') == 'v2'


def test_a_bump_whose_description_names_what_holds_main_waits_for_it(world: World) -> None:
    alert = world.forge.raise_alert()
    _bump(world, A, body=f'Refs Aetf/kluster-ops#{alert}')
    _ran(world)
    world.queue(A)

    assert list(world.land()) == [A]

    assert (world.main(), world.queued()) == ([], [A])


def test_a_bots_branch_that_a_session_works_on_lands_under_the_dispatch_that_names_it(world: World) -> None:
    _bump(world, A, (SOMEBODY, SOMEBODY))
    member = world.members[A]
    member.issue = BYSTANDER
    world.forge.add(BYSTANDER, 'area/ops', 'kind/task')
    front = f'issue: {BYSTANDER}\ndone: It lands.\nworkspace: b-a\n'
    world.claim(BYSTANDER, f'{front}role: builder\nowned: [more-0.md]\ncloses: true\nbranch: {member.branch}\n')
    world.claim(BYSTANDER, f'{front}role: review\nowned: []\npr: {member.number}\n')
    world.becomes(A, body=BODY.format(line=f'Closes Aetf/kluster-ops#{BYSTANDER}'))
    world.forge.keywords = True
    _ran(world)
    world.queue(A)

    assert not world.land()

    world.ended(A)
    assert _posted(world, A) == []


def _git_root(world: World) -> Path:
    return Path(run(world.checkout, 'jj', 'git', 'root').strip())


def test_a_waiting_landing_logs_the_lock_holders_status_when_it_changes_and_removes_it_on_release(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    checkout = merge.Jj(world.checkout)
    holder_path = _git_root(world) / merge.HOLDER
    first = ExitStack()
    holder_after_first_release: list[bool] = []
    try:
        note = first.enter_context(checkout.alone('session-holder', pull=4901))
        assert note is not None
        assert holder_path.exists()

        def release() -> None:
            first.close()
            holder_after_first_release.append(holder_path.exists())

        updated = 'waiting for the checks of #4901 at aaaaaaaaaaaa'
        clock = Clock(
            in_pause=[
                lambda: None,
                lambda: note(updated),
                lambda: note(updated),
                release,
            ]
        )
        with (
            caplog.at_level(logging.INFO),
            checkout.alone('session-waiter', pull=4902, wait=clock.wait()) as waiter_note,
        ):
            assert waiter_note is not None
            written = json.loads(holder_path.read_text(encoding='utf-8'))
            assert written == {
                'pid': os.getpid(),
                'session': 'session-waiter',
                'pull': 4902,
                'waiting': 'reading the queue',
            }
    finally:
        first.close()

    assert holder_after_first_release == [False]
    assert not holder_path.exists()
    waits = [r.getMessage() for r in caplog.records if merge.LOCK in r.getMessage()]
    assert len(waits) == 2
    assert all(token in waits[0] for token in (str(os.getpid()), 'session-holder', '#4901', 'reading the queue'))
    assert all(token in waits[1] for token in (str(os.getpid()), 'session-holder', '#4901', updated))


def test_a_killed_lock_holders_dead_pid_is_not_reported_and_its_status_file_is_replaced(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    root = _git_root(world)
    lock_path, holder_path = root / merge.LOCK, root / merge.HOLDER
    script = (
        'import fcntl, json, os, sys; from pathlib import Path; '
        'lock = Path(sys.argv[1]).open("a"); '
        'fcntl.flock(lock, fcntl.LOCK_EX); '
        'Path(sys.argv[2]).write_text('
        'json.dumps({"pid": os.getpid(), "session": "dead-session", "pull": None, "waiting": "pushing #1"}) + "\\n", '
        'encoding="utf-8"); '
        'print("ready", flush=True); '
        'sys.stdin.read()'
    )
    with process_sessions.started(
        [sys.executable, '-c', script, str(lock_path), str(holder_path)],
        stdin=process_sessions.PIPE,
        stdout=process_sessions.PIPE,
        text=True,
    ) as child:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == 'ready'
        dead_pid = child.pid

    assert child.returncode == -signal.SIGKILL
    assert json.loads(holder_path.read_text(encoding='utf-8'))['pid'] == dead_pid

    reheld = ExitStack()
    try:
        held_file = reheld.enter_context(lock_path.open('a'))
        fcntl.flock(held_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        clock = Clock(in_pause=[reheld.close])
        with (
            caplog.at_level(logging.INFO),
            merge.Jj(world.checkout).alone('session-fresh', pull=None, wait=clock.wait()) as note,
        ):
            assert note is not None
            written = json.loads(holder_path.read_text(encoding='utf-8'))
            assert written == {
                'pid': os.getpid(),
                'session': 'session-fresh',
                'pull': None,
                'waiting': 'reading the queue',
            }
            assert not holder_path.with_name(f'{merge.HOLDER}.new').exists()
    finally:
        reheld.close()

    assert not holder_path.exists()
    waits = [r.getMessage() for r in caplog.records if merge.LOCK in r.getMessage()]
    assert len(waits) == 1
    assert str(dead_pid) not in waits[0]
    assert 'dead-session' not in waits[0]


def test_a_queue_wide_landing_exits_immediately_when_another_live_queue_wide_landing_holds_the_lock(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    world.add(A)
    _ran(world)
    world.queue(A)
    holder_path = _git_root(world) / merge.HOLDER
    started = world.forge.clock.now
    world.forge.clock.in_pause = [
        lambda: pytest.fail('queue-wide landing must not sleep when another live queue-wide landing holds the lock')
    ]

    def no_follow(_self: object, _commit: str | None) -> bool:
        pytest.fail('queue-wide landing must not follow a deploy after yielding to a live queue-wide holder')

    monkeypatch.setattr(train.Chain, 'follow', no_follow)

    with ExitStack() as held:
        _ = held.enter_context(merge.Jj(world.checkout).alone('session-holder', pull=None))
        with caplog.at_level(logging.INFO):
            out = world.land(session=ELSEWHERE)

        assert out == {}
        assert world.forge.clock.now == started
        assert world.queued() == [A] and world.main() == []
        assert json.loads(holder_path.read_text(encoding='utf-8'))['session'] == 'session-holder'

    exits = [r.getMessage() for r in caplog.records if merge.LOCK in r.getMessage()]
    assert len(exits) == 1
    assert all(token in exits[0] for token in (str(os.getpid()), 'session-holder', 'for the queue'))


def test_a_queue_wide_landing_waits_for_a_named_lock_holder_and_drains_the_queue_on_release(world: World) -> None:
    world.add(A)
    _ran(world)
    world.queue(A)
    held = ExitStack()
    try:
        _ = held.enter_context(merge.Jj(world.checkout).alone('session-named', pull=4901))
        world.forge.clock.in_pause = [held.close]

        out = world.land(session=ELSEWHERE)
    finally:
        held.close()

    assert out == {}
    world.ended(A)


def test_a_landing_updates_the_lock_holder_phase_while_checking_and_landing(world: World) -> None:
    world.add(A)
    world.add(B)
    _ran(world)
    _moves(world)()
    world.queue(A, B)
    holder_path = _git_root(world) / merge.HOLDER
    seen_phases: list[str] = []

    def record_phase() -> None:
        seen_phases.append(str(json.loads(holder_path.read_text(encoding='utf-8'))['waiting']))

    world.forge.clock.in_pause = [record_phase]
    world.forge.before_merge = record_phase

    assert not world.land()

    assert not holder_path.exists()
    a_num, b_num = world.members[A].number, world.members[B].number
    assert len(seen_phases) == 2
    assert f'#{b_num}' in seen_phases[0]
    assert f'#{a_num}, #{b_num}' in seen_phases[0]
    assert seen_phases[1] == f'landing #{a_num}, #{b_num}'


def test_a_named_landing_leaves_the_lock_wait_and_follows_its_deploy_once_merged_and_closed_out(world: World) -> None:
    world.add(A)
    _ran(world)
    world.queue(A)
    world.forge.deploying = TAKES
    holder_path = _git_root(world) / merge.HOLDER
    deploy_started: list[datetime] = []

    def merge_and_close() -> None:
        world.forge.fast_forward(world.head(A))
        world.forge.unlabel_pull(world.members[A].number, QUEUE)
        deploy_started.append(world.forge.clock.now)

    def assert_following() -> None:
        assert world.forge.chain[-1].began is not None, 'still waiting on the lock after pull request closed out'

    with ExitStack() as held:
        _ = held.enter_context(merge.Jj(world.checkout).alone('session-holder'))
        world.forge.clock.in_pause = [merge_and_close, assert_following]

        out = world.land(asked=A)

        assert out == {}
        assert len(deploy_started) == 1
        assert world.forge.clock.now - deploy_started[0] >= timedelta(seconds=TAKES)
        assert [run_.bucket for run_ in world.forge.chain_runs()] == [Bucket.PASS]
        assert json.loads(holder_path.read_text(encoding='utf-8'))['session'] == 'session-holder'


def test_a_named_landing_stays_waiting_for_the_lock_while_its_merged_pull_request_still_owes_close_out(
    world: World,
) -> None:
    world.add(A)
    _ran(world)
    world.queue(A)
    world.forge.deploying = TAKES
    world.forge.fast_forward(world.head(A))
    assert A in world.queued()

    held = ExitStack()
    polls: list[str] = []

    def keep_holding() -> None:
        assert A in world.queued()
        polls.append('held')

    def release() -> None:
        assert A in world.queued()
        polls.append('released')
        held.close()

    try:
        _ = held.enter_context(merge.Jj(world.checkout).alone('session-holder'))
        world.forge.clock.in_pause = [keep_holding, release]

        out = world.land(asked=A)
    finally:
        held.close()

    assert polls == ['held', 'released']
    assert out == {}
    world.ended(A)
    assert [run_.bucket for run_ in world.forge.chain_runs()] == [Bucket.PASS]


@pytest.mark.parametrize('state', ['OPEN', 'CLOSED'], ids=['left-out', 'closed-without-merge'])
def test_a_named_landing_leaves_the_lock_wait_when_its_pull_request_leaves_the_queue_unmerged(
    world: World, state: str
) -> None:
    world.add(A)
    _ran(world)
    world.queue(A)
    holder_path = _git_root(world) / merge.HOLDER

    def leave_queue() -> None:
        world.withdraw(A)
        if state == 'CLOSED':
            world.becomes(A, state='CLOSED')

    with ExitStack() as held:
        _ = held.enter_context(merge.Jj(world.checkout).alone('session-holder'))
        world.forge.clock.in_pause = [
            leave_queue,
            lambda: pytest.fail('still waiting on the lock after pull request left the queue'),
        ]

        out = world.land(asked=A)

        assert out == {A: train.UNQUEUED}
        assert json.loads(holder_path.read_text(encoding='utf-8'))['session'] == 'session-holder'


def test_a_transient_forge_error_during_the_lock_wait_warns_and_keeps_waiting(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.add(A)
    _ran(world)
    world.queue(A)
    holder_path = _git_root(world) / merge.HOLDER

    with ExitStack() as held:
        _ = held.enter_context(merge.Jj(world.checkout).alone('session-holder'))
        world.forge.fail.add('pull-request')
        world.forge.clock.in_pause = [
            lambda: None,
            lambda: world.withdraw(A),
            lambda: pytest.fail('still waiting on the lock after pull request left the queue'),
        ]

        with caplog.at_level(logging.WARNING):
            out = world.land(asked=A)

        assert out == {A: train.UNQUEUED}
        assert any(
            r.levelno == logging.WARNING and f'#{world.members[A].number}' in r.getMessage() for r in caplog.records
        )
        assert json.loads(holder_path.read_text(encoding='utf-8'))['session'] == 'session-holder'


def test_a_named_landing_releases_the_lock_once_its_pull_request_closes_out_leaving_others_queued(world: World) -> None:
    world.add(A)
    world.add(B)
    _ran(world)
    world.queue(A)
    world.forge.deploying = TAKES
    root = _git_root(world)
    lock_path, holder_path = root / merge.LOCK, root / merge.HOLDER
    world.forge.before_merge = lambda: world.queue(B)
    lock_free: list[bool] = []

    def check_lock_released() -> None:
        if world.forge.requests[world.members[A].number].state == 'MERGED' and A not in world.queued():
            assert not holder_path.exists()
            with lock_path.open('a') as probe:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock_free.append(True)
        else:
            world.forge.clock.in_pause.insert(0, check_lock_released)

    world.forge.clock.in_pause = [check_lock_released]

    out = world.land(asked=A)

    assert out == {}
    world.ended(A)
    assert world.queued() == [B]
    assert world.pushes(B) == 1
    assert lock_free == [True]


@pytest.mark.parametrize('reason', ['conflict', 'red', 'external-blocker'])
def test_a_named_landing_releases_the_lock_when_left_out_or_blocked_without_landing_others(
    world: World, reason: str
) -> None:
    if reason == 'conflict':
        world.add(A, {'shared.txt': 'as a has it\n'})
    else:
        world.add(A)
    world.add(B)
    if reason == 'red':
        world.forge.fails = lambda files: ('checks',) if 'a.txt' in files else ()
    _ran(world)
    if reason == 'conflict':
        _ = _moves(world, 'shared.txt', 'as main has it\n')()
    elif reason == 'external-blocker':
        world.forge.add(BYSTANDER, 'area/ops', 'kind/task')
        world.forge.link(BYSTANDER, world.members[A].issue)
    world.queue(A, B)

    out = world.land(asked=A)

    assert list(out) == [A]
    world.ended()
    assert world.pushes(B) == 1
    assert not (_git_root(world) / merge.HOLDER).exists()
    if reason == 'external-blocker':
        assert f'#{BYSTANDER}' in out[A]
        assert world.queued() == [A, B]
    else:
        assert world.queued() == [B]


@pytest.mark.parametrize('how', ['blocker', 'lower'])
def test_a_named_landing_lands_a_queued_member_that_unblocks_its_pull_request(world: World, how: str) -> None:
    world.add(B)
    if how == 'lower':
        world.add(A, on='the-b')
    else:
        world.add(A)
        world.forge.link(world.members[B].issue, world.members[A].issue)
    _ran(world)
    # Queue `A` ahead of `B` so `A` is held in `_free` while `B` is free.
    world.queue(A, B)

    assert not world.land(asked=A)

    world.ended(A, B)
    assert world.main() == [B, A]


def test_waiting_for_own_runs_wakes_when_another_pull_request_joins_the_queue(world: World) -> None:
    # `B` finishes its own run before `A` and `C` are pushed, so `A` and `C` are pending while `B` is green.
    world.add(B)
    _ran(world)
    world.add(A)
    world.add(C)
    world.queue(A)
    started = world.forge.clock.now
    landed_at: dict[str, datetime] = {}

    def record_b_merge() -> None:
        landed_at[B] = world.forge.clock.now

    world.forge.before_merge = record_b_merge
    # Queue still-pending `C` on the first pause (must not spin), then already-green `B` on the second.
    world.forge.clock.in_pause = [lambda: world.queue(C), lambda: world.queue(B)]

    assert not world.land()

    world.ended(A, B, C)
    assert B in landed_at and landed_at[B] - started < timedelta(seconds=TAKES)
    assert world.main()[0] == B


def test_waiting_for_own_runs_wakes_immediately_when_the_waited_pull_request_is_withdrawn(world: World) -> None:
    world.add(A)
    world.queue(A)
    started = world.forge.clock.now
    world.forge.clock.in_pause = [lambda: world.withdraw(A)]

    out = world.land()

    assert out == {}
    world.ended()
    assert not world.queued()
    assert world.forge.clock.now - started < timedelta(seconds=TAKES)


@pytest.mark.parametrize('how', ['red', 'parted'])
def test_a_stale_round_one_hold_does_not_overwrite_left_out_reason_in_round_two(world: World, how: str) -> None:
    world.add(B)
    if how == 'parted':
        world.add(A, on='the-b')
        world.build(B, {'b.txt': 'the work of b, revised\n'}, 'main@origin')
        world.push(B)
        world.review(B)
        _ran(world)
    else:
        # `B` is green while `A` is still pending in round 1 (so `A` enters `self.held`), then fails by round 2.
        _ran(world)
        world.add(A)
        world.forge.link(world.members[B].issue, world.members[A].issue)
        world.forge.fails = lambda files: ('checks',) if 'a.txt' in files else ()
        world.forge.before_merge = lambda: setattr(
            world.forge.clock, 'now', world.forge.clock.now + timedelta(seconds=TAKES)
        )
    # Queue `A` ahead of `B` so round 1 records `self.held[A]` before landing `B`.
    world.queue(A, B)

    out = world.land(asked=A)

    assert list(out) == [A]
    assert 'waits for' not in out[A]
    assert world.answers(A)
    world.ended(B)
    assert not world.queued()
    if how == 'red':
        assert 'checks' in out[A]


@pytest.mark.parametrize('outcome', ['merged-externally', 'merged-on-lock-wait', 'withdrawn-on-lock-wait'])
def test_a_named_landing_clears_a_stale_hold_when_its_pull_request_merges_or_leaves_the_queue(
    world: World, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    if outcome == 'merged-externally':
        world.add(A)
        _ran(world)
        world.forge.add(BYSTANDER, 'area/ops', 'kind/task')
        world.forge.link(BYSTANDER, world.members[A].issue)
        world.queue(A)
        holder_path = _git_root(world) / merge.HOLDER
        real_pull = world.forge.pull_request
        saw_held = False
        merged = False

        def pull_request(number: int) -> PullRequest:
            nonlocal saw_held, merged
            if holder_path.exists():
                saw_held = True
            elif saw_held and not merged and number == world.members[A].number:
                merged = True
                world.forge.fast_forward(world.head(A))
            return real_pull(number)

        monkeypatch.setattr(world.forge, 'pull_request', pull_request)

        out = world.land(asked=A)

        assert merged and out == {}
        assert world.main() == [A]
        return

    alert = world.forge.raise_alert()
    world.add(A)
    world.add(B, refs=alert)
    _ran(world)
    world.queue(A, B)
    world.forge.deploying = TAKES
    held = ExitStack()
    calls = 0
    real_alone = merge.Jj.alone

    def settle() -> None:
        if outcome == 'merged-on-lock-wait':
            world.forge.merge_by_hand(world.members[A].number)
            world.forge.unlabel_pull(world.members[A].number, QUEUE)
        else:
            world.withdraw(A)

    @contextmanager
    def contend(
        self: merge.Jj,
        session: str,
        *,
        pull: int | None = None,
        wait: Wait | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> Generator[Callable[[str], None] | None]:
        nonlocal calls
        calls += 1
        if calls == 2:
            _ = held.enter_context(real_alone(self, 'session-holder'))
            world.forge.clock.in_pause.insert(0, settle)
        with real_alone(self, session, pull=pull, wait=wait, stop=stop) as note:
            yield note

    monkeypatch.setattr(merge.Jj, 'alone', contend)
    try:
        out = world.land(asked=A)
    finally:
        held.close()

    assert calls == 2
    if outcome == 'merged-on-lock-wait':
        assert out == {}
        assert world.forge.requests[world.members[A].number].state == 'MERGED'
    else:
        assert out == {A: train.UNQUEUED}
        world.ended(B)


def test_a_named_landing_does_not_leak_another_members_round_one_hold_after_closing_out(world: World) -> None:
    world.add(A)
    world.add(B, on='the-a')
    _ran(world)
    # Queue stacked `B` ahead of `A` so round 1 records `self.held[B]` while landing `A`.
    world.queue(B, A)

    out = world.land(asked=A)

    assert out == {}
    world.ended(A)
    assert world.queued() == [B]
    assert world.pushes(B) == 1
