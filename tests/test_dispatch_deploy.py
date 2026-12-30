"""What holds a landing at `main`, and the deploy followed after it, run with the pinned `jj` against `memory_forge`.

The deploy chain is `memory_forge.RemoteForge`'s, on the clock that only a
pause advances. What a pause of a landing runs stands for another session: a
label it puts on, or a landing of its own on the same machine, which goes on
only where the first one does not hold the machine's lock.
"""

from __future__ import annotations

import fcntl
import json
import logging
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pinned_tools
import process_sessions
import pytest
from memory_forge import SESSION, TAKES, World, run

from kluster.scripts.dispatch import brief, claim, filing, holds, ledger, merge
from kluster.scripts.dispatch.claim import Precondition, Refused
from kluster.scripts.dispatch.deploy import OPERATOR, Chain, Stopped
from kluster.scripts.dispatch.forge import CODE, Bucket, Deploy, ForgeError, Issue, Merge
from kluster.scripts.dispatch.merge import Asked, Jj, NoWord

ELSEWHERE = 'session-of-another-machine'
#: An issue of the ledger that is no member's.
READING = 800
LABELS = ('area/ops', 'kind/task')
A, B, C = 'a', 'b', 'c'
#: How long a run of the deploy chain takes where a case waits for one, in
#: seconds: longer than the checks of one train and of the next.
DEPLOYING = 3 * TAKES


@pytest.fixture(scope='module', autouse=True)
def pinned_jj() -> None:
    """The pinned `jj`, refused when missing rather than skipped."""
    pinned_tools.require('jj')


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A repository with an empty queue, and the issue `READING` on its ledger."""
    world = World.made(tmp_path, monkeypatch)
    world.forge.add(READING, *LABELS, title='the reading')
    return world


def _green(world: World, *names: str) -> None:
    """The own run of each member ends."""
    for name in names:
        _ = world.head(name)
    world.forge.clock.now += timedelta(hours=1)


def _once_landed(world: World, name: str, then: Callable[[], object]) -> Callable[[], None]:
    """`then`, in the first pause with `name` on `main`, which is one of the wait for its deploy."""

    def pause() -> None:
        if world.forge.requests[world.members[name].number].state == 'MERGED':
            _ = then()
        else:
            world.forge.clock.in_pause.insert(0, pause)

    return pause


def _carried(world: World) -> list[list[str]]:
    """The members that each run of the chain carried which was not replaced, the oldest run first."""
    seen: set[str] = set()
    carried: list[list[str]] = []
    for one in world.forge.chain:
        if one.bucket is Bucket.CANCEL:
            continue
        files = {path.removesuffix('.txt') for path in world.git('ls-tree', '-r', '--name-only', one.head).split()}
        carried.append(sorted((files & world.members.keys()) - seen))
        seen |= files
    return carried


# -- what holds a landing ------------------------------------------------------


def _blocked(world: World) -> str:
    world.forge.link(READING, world.members[A].issue)
    return f'#{READING}'


def _main_held(world: World) -> str:
    holds.hold(world.forge, READING, 'A reading is under way.', ELSEWHERE)
    return f'#{READING}'


def _deploy_failed(world: World) -> str:
    return f'#{world.forge.raise_alert()}'


@pytest.mark.parametrize('late', [False, True], ids=['as-the-train-is-built', 'as-its-checks-run'])
@pytest.mark.parametrize('held', [_blocked, _main_held, _deploy_failed])
def test_a_held_pull_request_keeps_its_place_and_says_what_it_waits_for(
    world: World, held: Callable[[World], str], late: bool
) -> None:
    world.add(A)
    world.queue(A)
    named: list[str] = []
    if late:
        # Its own run is under way as the landing starts.
        world.forge.clock.in_pause = [lambda: named.append(held(world))]
    else:
        _green(world, A)
        named.append(held(world))

    out = world.land()

    world.ended()
    assert world.queued() == [A] and not world.answers(A)
    assert named[0] in out[A]


def test_what_holds_one_member_as_its_train_waits_lets_the_others_land(world: World) -> None:
    world.add(A)
    world.add(B)
    _green(world, A, B)
    world.queue(A, B)
    world.forge.clock.in_pause = [lambda: _blocked(world)]

    assert list(world.land()) == [A]

    world.ended(B)
    assert world.queued() == [A]


def test_a_pull_request_built_on_one_that_is_held_waits_for_that_one(world: World) -> None:
    world.add(A)
    world.add(B, on='the-a')
    _green(world, A, B)
    world.queue(A, B)
    _ = _blocked(world)

    out = world.land()

    world.ended()
    assert f'#{world.members[A].number}' in out[B]


@pytest.mark.parametrize(('order', 'moves'), [((A, B), 1), ((B, A), 2)], ids=['below-it', 'behind-it'])
def test_a_blocker_that_another_member_closes_holds_until_that_one_lands(
    world: World, order: tuple[str, str], moves: int
) -> None:
    world.add(A)
    world.add(B)
    _green(world, A, B)
    world.queue(*order)
    world.forge.link(world.members[A].issue, world.members[B].issue)

    assert not world.land()

    world.ended(A, B)
    assert (world.main(), world.moves()) == ([A, B], moves)


def test_a_blocker_of_another_repository_is_not_closed_by_the_merge_of_the_same_number_here(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (A, B):
        world.add(name)
    _green(world, A, B)
    world.queue(B, A)
    elsewhere = replace(world.forge.issue(world.members[B].issue), repository=CODE)

    def blockers(number: int) -> list[Issue]:
        return [elsewhere] if number == world.members[A].issue else []

    monkeypatch.setattr(world.forge, 'blockers', blockers)

    out = world.land()

    world.ended(B)
    assert f'{CODE}#{elsewhere.number}' in out[A]


def test_the_repair_of_a_failed_deploy_lands_alone_and_its_deploy_lets_the_others_land(world: World) -> None:
    """It goes past an issue that holds `main` too."""
    alert = world.forge.raise_alert()
    world.add(A)
    world.add(B, refs=alert)
    world.add(C, refs=READING)
    _green(world, A, B, C)
    _ = _main_held(world)
    world.queue(A, B, C)
    world.forge.deploying = DEPLOYING

    out = world.land()

    assert list(out) == [A] and f'#{READING}' in out[A]
    world.ended(B, C)
    assert not world.forge.issue(alert).open
    assert _carried(world) == [[B], [C]]


@pytest.mark.parametrize('unlisted', [0, 60], ids=['listed', 'not-listed-yet'])
def test_what_lands_under_a_hold_has_a_deploy_of_its_own(world: World, unlisted: float) -> None:
    """One deploy runs as it lands, a second waits for its turn, and another member names the issue that holds `main`."""
    for name in (A, B):
        world.add(name)
    for name in (C, 'd'):
        world.add(name, refs=READING)
    _green(world, A, B, C, 'd')
    world.forge.deploying, world.forge.unlisted = DEPLOYING, unlisted
    world.queue(A)
    world.forge.clock.in_pause = [_once_landed(world, A, lambda: _second_deploy(world))]

    assert not world.land(asked=A)
    assert not world.land(asked='d')

    world.ended(A, B, C, 'd')
    assert _carried(world) == [[A], [B], [C], ['d']]


def test_two_that_are_held_apart_as_their_train_waits_have_a_deploy_each(world: World) -> None:
    """The upper one is green on the lower one by the time that lands."""
    for name in (A, B):
        world.add(name, refs=READING)
    _green(world, A, B)
    world.forge.deploying = DEPLOYING
    world.queue(A, B)
    world.forge.clock.in_pause = [lambda: _main_held(world)]

    assert not world.land()

    world.ended(A, B)
    assert _carried(world) == [[A], [B]]


def test_a_named_landing_under_a_hold_releases_after_closing_out_and_leaves_the_next_untouched(world: World) -> None:
    for name in (A, B):
        world.add(name, refs=READING)
    _green(world, A, B)
    _ = _main_held(world)
    world.queue(A, B)
    world.forge.deploying = DEPLOYING

    assert not world.land(asked=A)

    world.ended(A)
    assert world.queued() == [B] and world.pushes(B) == 1

    # A second named landing waits for the deploy chain to be at rest and lands `B` on its own deploy.
    assert not world.land(asked=B)

    world.ended(A, B)
    assert _carried(world) == [[A], [B]]


def test_a_named_landing_waits_for_a_queued_repair_of_a_failed_deploy_that_unblocks_it(world: World) -> None:
    alert = world.forge.raise_alert()
    world.add(A)
    world.add(B, refs=alert)
    _green(world, A, B)
    world.queue(A, B)
    world.forge.deploying = DEPLOYING

    assert not world.land(asked=A)

    world.ended(A, B)
    assert not world.forge.issue(alert).open
    assert _carried(world) == [[B], [A]]


def test_queue_wide_landing_exits_after_deploy_leaving_pull_requests_queued_during_deploy_untouched(
    world: World,
) -> None:
    world.add(A)
    world.add(B)
    _green(world, A, B)
    world.queue(A)
    world.forge.deploying = DEPLOYING
    world.forge.clock.in_pause = [_once_landed(world, A, lambda: world.queue(B))]

    assert not world.land()

    world.ended(A)
    assert world.queued() == [B] and world.pushes(B) == 1
    assert _carried(world) == [[A]]


def test_queue_wide_landing_exits_after_deploy_when_remaining_holds_are_not_a_deploy_alert(world: World) -> None:
    for name in (A, B, C):
        world.add(name)
    _green(world, A, B, C)
    _ = _blocked(world)
    world.queue(A, B)
    world.forge.deploying = DEPLOYING
    world.forge.clock.in_pause = [_once_landed(world, B, lambda: world.queue(C))]

    out = world.land()

    assert list(out) == [A] and f'#{READING}' in out[A]
    world.ended(B)
    assert world.queued() == [A, C] and world.pushes(C) == 1
    assert _carried(world) == [[B]]


def test_queue_wide_landing_continues_after_following_an_in_progress_repair_deploy(world: World) -> None:
    """Another session landed the repair and exited before its deploy ended; this landing follows it and unblocks `A`."""
    alert = world.forge.raise_alert()
    world.add(A)
    world.add(B, refs=alert)
    _green(world, A, B)
    world.forge.deploying = DEPLOYING
    world.queue(B)
    world.forge.clock.in_pause = [_once_landed(world, B, _stop)]
    with pytest.raises(_Killed):
        _ = world.land(session=ELSEWHERE, asked=B)
    assert world.forge.issue(alert).open
    world.queue(A)

    assert not world.land()

    world.ended(A, B)
    assert not world.forge.issue(alert).open
    assert _carried(world) == [[B], [A]]


def _second_deploy(world: World) -> None:
    """Another session lands `B`, holds `main`, and queues what names the issue that does."""
    world.queue(B)
    world.forge.clock.in_pause = [_once_landed(world, B, _stop)]
    with pytest.raises(_Killed):
        _ = world.land(session=ELSEWHERE, asked=B)
    _ = _main_held(world)
    world.queue(C, 'd')


class _Killed(BaseException):
    """The command of another session ending where it stands."""


def _stop() -> None:
    raise _Killed


def test_a_hold_that_is_lifted_holds_nothing(world: World) -> None:
    world.add(A)
    _green(world, A)
    world.queue(A)
    _ = _main_held(world)
    assert list(world.land()) == [A]

    holds.lift(world.forge, READING, None, SESSION)

    assert not world.land()
    world.ended(A)


def test_a_hold_is_refused_while_another_issue_holds_main(world: World) -> None:
    world.forge.add(READING + 1, *LABELS)
    _ = _main_held(world)

    with pytest.raises(Refused, match=f'#{READING}') as refused:
        holds.hold(world.forge, READING + 1, 'Another reading.', SESSION)

    assert [refusal.precondition for refusal in refused.value.refusals] == [Precondition.MAIN_HELD]
    assert [issue.number for issue in holds.blocking(world.forge)] == [READING]


def test_a_hold_on_a_closed_issue_is_refused(world: World) -> None:
    world.forge.close(READING, 'Done.')

    with pytest.raises(Refused) as refused:
        holds.hold(world.forge, READING, 'A reading is under way.', SESSION)

    assert [refusal.precondition for refusal in refused.value.refusals] == [Precondition.ISSUE_CLOSED]


def test_a_filed_issue_blocks_the_one_it_is_filed_for(world: World) -> None:
    world.add(A)
    _green(world, A)
    world.queue(A)

    url = filing.file(world.forge, title='a ruling', body='', labels=LABELS, blocks=world.members[A].issue)

    assert f'#{url.rsplit("/", 1)[1]} ' in world.land()[A]


def test_nothing_is_filed_to_block_an_issue_that_is_closed(world: World) -> None:
    world.forge.close(READING, 'Done.')
    before = len(world.forge.issues())

    with pytest.raises(filing.FilingRefused):
        _ = filing.file(world.forge, title='a ruling', body='', labels=LABELS, blocks=READING)

    assert len(world.forge.issues()) == before


def test_a_filed_issue_whose_link_fails_is_named_and_not_filed_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(blocker: int, blocked: int) -> None:
        raise ForgeError(f'no link of #{blocker} to #{blocked}')

    monkeypatch.setattr(world.forge, 'link', fails)

    with pytest.raises(ForgeError) as failed:
        _ = filing.file(world.forge, title='a ruling', body='', labels=LABELS, blocks=READING)

    [filed] = [issue for issue in world.forge.issues() if issue.title == 'a ruling']
    assert f'/{filed.number} is filed' in str(failed.value)


def test_the_alert_issue_of_the_chain_is_claimed_as_it_is_and_no_other_alert(world: World, tmp_path: Path) -> None:
    alert = world.forge.raise_alert()
    other = alert + 1
    world.forge.add(other, ledger.ALERT)
    path = tmp_path / 'brief.md'

    def claims(issue: int) -> None:
        front = f'issue: {issue}\nrole: builder\ndone: It deploys.\nowned: [a.txt]\ncloses: false\nbranch: repair\n'
        _ = path.write_text(f'---\n{front}workspace: b-repair-{issue}\n---\n')
        dispatch = claim.Dispatch(brief.read(path.read_bytes()), SESSION)
        _ = claim.claim(world.forge, dispatch, issue)

    claims(alert)
    assert ledger.claimed(world.forge.issue(alert))
    with pytest.raises(Refused) as refused:
        claims(other)
    assert Precondition.UNLABELED in {refusal.precondition for refusal in refused.value.refusals}


# -- the deploy ----------------------------------------------------------------


def test_a_landing_stays_until_its_deploy_has_ended_and_holds_no_other_off(world: World) -> None:
    """Another one runs whole on the same machine as this one waits, and its deploy replaces none that has begun."""
    world.add(A)
    world.add(B)
    _green(world, A, B)
    world.queue(A)
    world.forge.deploying = DEPLOYING
    ended: list[Bucket] = []

    def another() -> None:
        world.queue(B)
        assert not world.land(session=ELSEWHERE, asked=B)
        ended.extend(one.bucket for one in world.forge.chain)

    world.forge.clock.in_pause = [_once_landed(world, A, another)]

    assert not world.land(asked=A)

    world.ended(A, B)
    assert ended == [Bucket.PASS, Bucket.PASS]


def test_a_change_whose_deploy_was_replaced_is_deployed_by_the_newer_one(world: World) -> None:
    for name in (A, B, C):
        world.add(name)
    _green(world, A, B, C)
    world.forge.deploying = DEPLOYING

    def lands(name: str) -> None:
        """Another session lands `name`, and ends before its deploy does."""
        world.queue(name)
        world.forge.clock.in_pause = [_once_landed(world, name, _stop)]
        with pytest.raises(_Killed):
            _ = world.land(session=ELSEWHERE, asked=name)

    lands(A)
    world.queue(B)
    world.forge.clock.in_pause = [_once_landed(world, B, lambda: lands(C))]

    assert not world.land(asked=B)

    assert [one.bucket for one in world.forge.chain] == [Bucket.PASS, Bucket.CANCEL, Bucket.PASS]
    assert _carried(world) == [[A], [B, C]]


def test_a_failed_deploy_ends_the_landing_and_holds_the_next(world: World) -> None:
    world.add(A)
    world.add(B)
    _green(world, A, B)
    world.queue(A)
    world.forge.undeployable = {'a.txt'}

    with pytest.raises(Stopped) as stopped:
        _ = world.land(asked=A)

    world.ended(A)
    [alert] = [issue for issue in world.forge.issues() if issue.deploy_alert]
    assert f'#{alert.number}' in str(stopped.value)
    world.queue(B)
    assert f'#{alert.number}' in world.land()[B]
    assert world.forge.issue(alert.number).open


def _run(number: int, bucket: Bucket, started: int) -> Deploy:
    """A run of the chain, `started` in minutes; one of a higher `number` is of a newer commit."""
    return Deploy(number, f'{number:040x}', bucket, datetime(2026, 12, 24, tzinfo=UTC) + timedelta(minutes=started))


@pytest.mark.parametrize(
    'runs',
    [
        [_run(2, Bucket.PENDING, 10), _run(1, Bucket.FAIL, 0)],
        [_run(2, Bucket.CANCEL, 10), _run(1, Bucket.PASS, 0)],
        [_run(2, Bucket.FAIL, 10), _run(1, Bucket.PASS, 20)],
        [_run(2, Bucket.PASS, 10), _run(1, Bucket.FAIL, 20)],
    ],
    ids=['a-repair-under-way', 'the-newest-stopped-by-hand', 'an-older-run-again', 'an-older-run-again-that-failed'],
)
def test_the_alert_of_a_failed_deploy_stands_until_the_newest_run_and_the_last_to_start_succeeded(
    world: World, monkeypatch: pytest.MonkeyPatch, runs: list[Deploy]
) -> None:
    alert = world.forge.raise_alert()
    monkeypatch.setattr(world.forge, 'chain_runs', lambda: runs)
    world.add(A)
    _green(world, A)
    world.queue(A)

    assert f'#{alert}' in world.land(asked=A)[A]
    assert world.forge.issue(alert).open


def test_a_repair_that_would_close_the_alert_of_a_failed_deploy_is_not_queued(world: World) -> None:
    alert = world.forge.raise_alert()
    world.add(A)
    number = world.members[A].number
    world.becomes(A, body=f'{world.forge.requests[number].body}\nCloses Aetf/kluster-ops#{alert}\n')

    with pytest.raises(Refused, match=f'closes #{alert}, the alert issue'):
        world.queue(A)

    assert not world.queued()


def test_a_change_that_no_deploy_starts_for_is_waited_for_no_longer_than_a_run_takes_to_be_listed(
    world: World,
) -> None:
    world.add(A)
    _green(world, A)
    world.queue(A)
    world.forge.unlisted = None
    since = world.forge.clock.now

    with pytest.raises(Stopped, match='no run of the deploy chain'):
        _ = world.land(asked=A)

    world.ended(A)
    assert world.forge.clock.now - since < timedelta(hours=1)


SHOWN, WORD = 'the worker is replaced', 'Replace the worker.\nTonight is fine.'


def test_a_deploy_at_the_approval_is_asked_for_on_the_issue_whose_record_names_the_step(world: World) -> None:
    world.add(A, closes=False)
    world.add(B)
    _green(world, A, B)
    world.queue(A, step=SHOWN, word=WORD, remains='The approval.')
    world.queue(B)
    world.forge.stepping = {'a.txt'}
    filed = len(world.forge.issues_)

    for _ in range(2):
        with pytest.raises(Stopped, match=OPERATOR):
            _ = world.land(asked=A)

    issue = world.members[A].issue
    assert [i.number for i in world.forge.issues(label=OPERATOR)] == [issue]
    [asked] = [c.body for c in world.forge.comments(issue) if c.body.startswith('**The deploy waits')]
    assert f'actions/runs/{world.forge.chain[-1].id}' in asked and SHOWN in asked
    assert '\n> Replace the worker.\n> Tonight is fine.\n' in asked
    assert len(world.forge.issues_) == filed


def test_a_deploy_at_the_approval_that_no_record_names_is_asked_for_on_an_issue_of_its_own(world: World) -> None:
    world.add(A)
    _green(world, A)
    world.queue(A)
    world.forge.stepping = {'a.txt'}

    for _ in range(2):
        with pytest.raises(Stopped, match=OPERATOR):
            _ = world.land(asked=A)

    [asked] = world.forge.issues(label=OPERATOR)
    assert f'actions/runs/{world.forge.chain[-1].id}' in asked.body
    assert f'#{world.members[A].number}' in asked.body
    assert not ledger.missing(asked.labels)


def test_a_landing_that_asks_for_an_approval_again_files_no_second_issue(world: World) -> None:
    """It asks in its round and again as it follows the deploy, before the forge lists by its label what it filed."""
    world.add(A)
    _green(world, A)
    world.queue(A)
    world.forge.stepping = {'a.txt'}
    world.forge.late = 10

    with pytest.raises(Stopped, match=OPERATOR):
        _ = world.land()

    assert len([issue for issue in world.forge.issues() if OPERATOR in issue.labels]) == 1


def test_an_approval_is_asked_for_while_the_queue_still_moves(world: World) -> None:
    for name in (A, B):
        world.add(name)
    _green(world, A)
    world.queue(A, B)
    world.forge.stepping = {'a.txt'}
    # A push whose run is under way as `A` lands.
    world.build(B, {'b.txt': 'the work of b, again\n'}, 'main@origin')
    world.push(B)
    world.review(B)
    world.queue(B)
    asked: list[bool] = []
    world.forge.clock.in_pause = [
        _once_landed(world, A, lambda: asked.append(bool(world.forge.issues(label=OPERATOR)) and world.queued() == [B]))
    ]

    with pytest.raises(Stopped, match=OPERATOR):
        _ = world.land()

    world.ended(A, B)
    assert asked == [True]


def test_a_step_of_physical_is_queued_on_a_word_and_with_its_issue_left_open(world: World) -> None:
    world.add(A)
    _green(world, A)

    with pytest.raises(NoWord):
        _ = Asked.of(world.members[A].number, world.members[A].reviewed, step=SHOWN)
    with pytest.raises(Refused) as refused:
        world.queue(A, step=SHOWN, word=WORD)

    assert Precondition.APPROVAL in {refusal.precondition for refusal in refused.value.refusals}
    assert not world.queued()


def _deploy_logs(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The deploy-completion log records emitted by `deploy`."""
    return [
        record
        for record in caplog.records
        if record.name == 'kluster.scripts.dispatch.deploy' and record.getMessage().startswith('deploy ')
    ]


def test_each_deploy_logs_its_url_conclusion_and_carried_pull_requests(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """Single-PR and replaced deploys each log once with their own carried pull requests alone."""
    for name in (A, B, C):
        world.add(name)
    _green(world, A, B, C)
    world.forge.deploying = DEPLOYING

    def lands(name: str) -> None:
        world.queue(name)
        world.forge.clock.in_pause = [_once_landed(world, name, _stop)]
        with pytest.raises(_Killed):
            _ = world.land(session=ELSEWHERE, asked=name)

    lands(A)
    world.queue(B)
    world.forge.clock.in_pause = [_once_landed(world, B, lambda: lands(C))]

    with caplog.at_level(logging.INFO, logger='kluster.scripts.dispatch.deploy'):
        assert not world.land(asked=B)

    first, cancelled, replaced = world.forge.chain
    assert [first.bucket, cancelled.bucket, replaced.bucket] == [Bucket.PASS, Bucket.CANCEL, Bucket.PASS]
    records = _deploy_logs(caplog)
    assert len(records) == 2 and [r.levelno for r in records] == [logging.INFO, logging.INFO]
    first_msg, replaced_msg = records[0].getMessage(), records[1].getMessage()
    pr_a, pr_b, pr_c = world.members[A].number, world.members[B].number, world.members[C].number
    assert f'/actions/runs/{first.id}' in first_msg and 'succeeded' in first_msg
    assert f'#{pr_a}' in first_msg and f'#{pr_b}' not in first_msg and f'#{pr_c}' not in first_msg
    assert f'/actions/runs/{replaced.id}' in replaced_msg and 'succeeded' in replaced_msg
    assert f'#{pr_b}' in replaced_msg and f'#{pr_c}' in replaced_msg and f'#{pr_a}' not in replaced_msg
    assert f'/actions/runs/{cancelled.id}' not in caplog.text


def test_queue_wide_landing_logs_back_to_back_trains_in_order(world: World, caplog: pytest.LogCaptureFixture) -> None:
    """An earlier train's deploy that ends while the next train runs checks is still logged before the next."""
    for name in (A, B):
        world.add(name)
    _green(world, A, B)
    world.forge.link(world.members[A].issue, world.members[B].issue)
    world.forge.deploying = TAKES // 2
    world.queue(B, A)

    with caplog.at_level(logging.INFO, logger='kluster.scripts.dispatch.deploy'):
        assert not world.land()

    assert world.moves() == 2
    first, second = world.forge.chain
    assert [first.bucket, second.bucket] == [Bucket.PASS, Bucket.PASS]
    records = _deploy_logs(caplog)
    assert len(records) == 2 and [r.levelno for r in records] == [logging.INFO, logging.INFO]
    first_msg, second_msg = records[0].getMessage(), records[1].getMessage()
    pr_a, pr_b = world.members[A].number, world.members[B].number
    assert f'/actions/runs/{first.id}' in first_msg and 'succeeded' in first_msg
    assert f'#{pr_a}' in first_msg and f'#{pr_b}' not in first_msg
    assert f'/actions/runs/{second.id}' in second_msg and 'succeeded' in second_msg
    assert f'#{pr_b}' in second_msg and f'#{pr_a}' not in second_msg


def test_a_failed_deploy_logs_its_carried_pull_requests_before_stopping(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.add(A)
    _green(world, A)
    world.queue(A)
    world.forge.undeployable = {'a.txt'}

    with caplog.at_level(logging.INFO, logger='kluster.scripts.dispatch.deploy'), pytest.raises(Stopped):
        _ = world.land(asked=A)

    [failed] = world.forge.chain
    records = _deploy_logs(caplog)
    assert len(records) == 1 and records[0].levelno == logging.WARNING
    message = records[0].getMessage()
    assert f'/actions/runs/{failed.id}' in message and 'failed' in message and f'#{world.members[A].number}' in message


def test_a_deploy_ending_during_rest_is_logged_once(world: World, caplog: pytest.LogCaptureFixture) -> None:
    """A deploy started elsewhere that finishes while `rest` waits for a held change is logged once."""
    world.add(A)
    world.add(B, refs=READING)
    _green(world, A, B)
    world.forge.deploying = DEPLOYING
    world.queue(A)
    world.forge.clock.in_pause = [_once_landed(world, A, _stop)]
    with pytest.raises(_Killed):
        _ = world.land(session=ELSEWHERE, asked=A)
    _ = _main_held(world)
    world.queue(B)

    with caplog.at_level(logging.INFO, logger='kluster.scripts.dispatch.deploy'):
        assert not world.land()

    first, second = world.forge.chain
    records = _deploy_logs(caplog)
    assert len(records) == 2
    assert (
        f'/actions/runs/{first.id}' in records[0].getMessage()
        and f'#{world.members[A].number}' in records[0].getMessage()
    )
    assert (
        f'/actions/runs/{second.id}' in records[1].getMessage()
        and f'#{world.members[B].number}' in records[1].getMessage()
    )


def test_a_deploy_carrying_no_listed_pull_requests_logs_cleanly_and_idle_follow_skips_merges(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    assert world.forge.remote is not None
    commit = world.forge.remote.commit('main', 'direct.txt', 'direct\n')
    run = Deploy(1, commit, Bucket.PASS, world.forge.clock.now)
    monkeypatch.setattr(world.forge, 'chain_runs', lambda: [run])
    merges_calls = 0
    real_merges = world.forge.merges

    def counting_merges() -> list[Merge]:
        nonlocal merges_calls
        merges_calls += 1
        return real_merges()

    monkeypatch.setattr(world.forge, 'merges', counting_merges)
    chain = Chain(world.forge, Jj(world.checkout), world.forge.clock.wait())

    with caplog.at_level(logging.INFO, logger='kluster.scripts.dispatch.deploy'):
        assert chain.follow(None) is False
    assert merges_calls == 0 and not _deploy_logs(caplog)

    with caplog.at_level(logging.INFO, logger='kluster.scripts.dispatch.deploy'):
        assert chain.follow(commit) is False
    records = _deploy_logs(caplog)
    assert len(records) == 1 and records[0].levelno == logging.INFO
    message = records[0].getMessage()
    assert run.url in message and 'succeeded' in message and 'no listed pull requests' in message


def test_two_chains_sharing_a_checkout_file_one_approval_issue_despite_listing_lag(world: World) -> None:
    world.add(A)
    _green(world, A)
    world.forge.stepping = {'a.txt'}
    world.forge.late = 10
    world.forge.fast_forward(world.head(A))
    checkout = Jj(world.checkout)
    first = Chain(world.forge, checkout, world.forge.clock.wait())
    second = Chain(world.forge, checkout, world.forge.clock.wait())

    first_msg = first.asks()
    # Label listing still hides the newly filed issue because the clock has not advanced past `late`.
    assert not world.forge.issues(label=OPERATOR)
    second_msg = second.asks()

    [filed] = [issue for issue in world.forge.issues() if OPERATOR in issue.labels]
    assert first_msg is not None and second_msg == first_msg
    assert f'#{filed.number}' in first_msg

    # Once the recorded issue is closed, a fresh chain verifies via direct GET and files a new open issue.
    world.forge.close(filed.number, 'Closed.')
    third = Chain(world.forge, checkout, world.forge.clock.wait())
    third_msg = third.asks()
    [reopened] = [issue for issue in world.forge.issues() if OPERATOR in issue.labels]
    assert third_msg is not None and reopened.number != filed.number and f'#{reopened.number}' in third_msg


def test_transient_forge_error_on_recorded_approval_issue_retries_without_filing_a_duplicate(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.add(A)
    _green(world, A)
    world.forge.stepping = {'a.txt'}
    # Keep listing lag longer than `Wait.poll` so retry still depends on the local record.
    world.forge.late = 600
    world.forge.fast_forward(world.head(A))
    checkout = Jj(world.checkout)
    first = Chain(world.forge, checkout, world.forge.clock.wait())
    first_msg = first.asks()
    [filed] = [issue for issue in world.forge.issues() if OPERATOR in issue.labels]
    assert not world.forge.issues(label=OPERATOR)

    real_issue = world.forge.issue
    failed = 0

    def flaky_issue(number: int) -> Issue:
        nonlocal failed
        if number == filed.number and failed < 2:
            failed += 1
            raise ForgeError('HTTP 502 Bad Gateway')
        return real_issue(number)

    monkeypatch.setattr(world.forge, 'issue', flaky_issue)
    second = Chain(world.forge, checkout, world.forge.clock.wait())

    with pytest.raises(ForgeError, match='502'):
        _ = second.asks()
    assert len([issue for issue in world.forge.issues_.values() if OPERATOR in issue.labels]) == 1

    # Retrying through `patient()` succeeds once the transient error clears, still under listing lag.
    second_msg = second.patient(second.asks)
    assert not world.forge.issues(label=OPERATOR)
    assert first_msg is not None and second_msg == first_msg
    assert failed == 2
    assert len([issue for issue in world.forge.issues_.values() if OPERATOR in issue.labels]) == 1


def test_gone_recorded_approval_issue_is_dropped_and_a_fresh_issue_is_filed(world: World) -> None:
    world.add(A)
    _green(world, A)
    world.forge.stepping = {'a.txt'}
    world.forge.fast_forward(world.head(A))
    [run_at_approval] = world.forge.chain_runs()
    opening = f'**The deploy waits for the approval of `physical`**: {run_at_approval.url}'
    root = Path(run(world.checkout, 'jj', 'git', 'root').strip())
    checkout = Jj(world.checkout)
    with checkout.asking() as asked:
        asked[opening] = 99999

    chain = Chain(world.forge, checkout, world.forge.clock.wait())
    msg = chain.asks()

    [filed] = [issue for issue in world.forge.issues() if OPERATOR in issue.labels]
    assert msg is not None and f'#{filed.number}' in msg
    assert json.loads((root / merge.ASKED).read_text(encoding='utf-8'))[opening] == filed.number


def test_asking_lock_is_independent_of_merge_lock_and_serializes_concurrent_holders(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = Path(run(world.checkout, 'jj', 'git', 'root').strip())
    ask_lock = root / merge.LOCK_ASK
    asked_path = root / merge.ASKED
    checkout = Jj(world.checkout)

    # `asking()` succeeds while `alone()` holds the merge lock, and tolerates a corrupt record file.
    _ = asked_path.write_text('{not valid json\n', encoding='utf-8')
    with checkout.alone(SESSION), checkout.asking() as asked:
        assert asked == {}
        asked['opening-a'] = 10
    assert json.loads(asked_path.read_text(encoding='utf-8')) == {'opening-a': 10}
    assert not asked_path.with_name(f'{merge.ASKED}.new').exists()

    # A concurrent process holding `asking()` blocks another caller on `LOCK_ASK` until it writes and releases.
    script = (
        'import sys; from pathlib import Path; '
        'from kluster.scripts.dispatch.merge import Jj; '
        'checkout = Jj(Path(sys.argv[1])); '
        'cm = checkout.asking(); '
        'asked = cm.__enter__(); '
        'asked["opening-b"] = 20; '
        'print("locked", flush=True); '
        'sys.stdin.read(); '
        'cm.__exit__(None, None, None)'
    )
    with process_sessions.started(
        [sys.executable, '-c', script, str(world.checkout)],
        stdin=process_sessions.PIPE,
        stdout=process_sessions.PIPE,
        text=True,
    ) as child:
        assert child.stdout is not None and child.stdin is not None
        assert child.stdout.readline().strip() == 'locked'
        contended = False
        real_flock = fcntl.flock

        def flock(fd: Any, operation: int) -> None:
            nonlocal contended
            if operation == fcntl.LOCK_EX:
                with pytest.raises(BlockingIOError):
                    real_flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                contended = True
                assert child.stdin is not None
                child.stdin.close()
            real_flock(fd, operation)

        monkeypatch.setattr(fcntl, 'flock', flock)
        with checkout.asking() as asked:
            assert contended
            assert asked == {'opening-a': 10, 'opening-b': 20}
        assert child.wait(timeout=10) == 0
    assert ask_lock.exists()
