"""The turn a merge takes, against `memory_forge`'s forge and a clock of the case's own, which only a pause advances.

What happens beside the waiting merge happens in its pauses, at the times a
case sets. The waits are the ones `dispatch merge` runs with, so a time here
is measured against `turn.GRACE` and `Wait.round`. What a merge does with its
branch while it waits is `test_dispatch_merge`'s.
"""

from __future__ import annotations

import os
import signal
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import pytest
from memory_forge import MemoryForge

from kluster.scripts.dispatch import turn
from kluster.scripts.dispatch.forge import Bucket, Carrier, Check, ForgeError, PullRequest, Wait

#: The pull request whose merge the case runs.
MINE = 20
#: Two others that merge beside it, one numbered before it and one after.
OLDER, NEWER = 10, 30

PENDING = [Check('checks', Bucket.PENDING)]
PASSED = [Check('checks', Bucket.PASS)]


@dataclass
class Forge(MemoryForge):
    """`memory_forge`'s forge, with open pull requests, the turn's label, and the checks of each."""

    reported: dict[int, list[Check]] = field(default_factory=dict[int, list[Check]])
    #: How many readings of the queue fail from here on.
    failing: int = 0

    def __post_init__(self) -> None:
        self.defined.add(turn.LABEL)
        for number in (OLDER, MINE, NEWER):
            self.requests[number] = PullRequest(number, '', '', 'OPEN', '', f'the head of {number}', '', ())

    def carriers(self, label: str) -> list[Carrier]:
        if self.failing:
            self.failing -= 1
            raise ForgeError('the listing failed')
        return super().carriers(label)

    def checks(self, number: int) -> list[Check]:
        return self.reported.get(number, PASSED)

    def merges(self, number: int) -> None:
        self.requests[number] = replace(self.requests[number], state='MERGED')

    def pushes(self, number: int) -> None:
        self.requests[number] = replace(self.requests[number], head=f'the next head of {number}')

    def carry(self) -> set[int]:
        """The pull requests the label is on, a merged one included."""
        return {number for number, _ in self.carried}


@dataclass
class Clock:
    """A clock only a pause advances, and what happens elsewhere at a time on it."""

    at: dict[float, Callable[[], object]] = field(default_factory=dict[float, Callable[[], object]])
    now: float = 0

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for due in sorted(time for time in self.at if time <= self.now):
            self.at.pop(due)()

    def wait(self) -> Wait:
        return Wait(sleep=self.sleep, clock=lambda: self.now)


#: The pause between two readings of the queue, by which a turn comes later than what brought it;
#: two where a holder is passed, one to take its label off and one to read the queue without it.
PAUSE = Wait().queue


def _came(forge: Forge, clock: Clock) -> float:
    """When the turn of `MINE` came."""
    with turn.taken(forge, [MINE], clock.wait()):
        return clock.now


@pytest.mark.parametrize('first', [OLDER, NEWER])
def test_the_later_label_waits_until_the_pull_request_ahead_of_it_merges(first: int) -> None:
    """The merge ahead does nothing to end its turn: its pull request is open no longer."""
    forge = Forge(reported={first: PENDING})
    forge.label_pull(first, turn.LABEL)
    clock = Clock({1500: lambda: forge.merges(first)})

    with turn.taken(forge, [first], Clock().wait()):
        assert _came(forge, clock) == 1500

    assert first in forge.carry()


def test_a_holder_that_died_is_passed_after_the_grace_and_not_before() -> None:
    forge = Forge()
    forge.label_pull(OLDER, turn.LABEL)

    assert _came(forge, clock := Clock()) == pytest.approx(turn.GRACE, abs=2 * PAUSE)
    assert clock.now >= turn.GRACE
    assert forge.carry() == {MINE}


def test_a_holder_that_pushed_a_new_head_is_not_passed() -> None:
    forge = Forge()
    forge.label_pull(OLDER, turn.LABEL)
    pushed = turn.GRACE - 100
    merged = pushed + turn.GRACE - 100

    clock = Clock({pushed: lambda: forge.pushes(OLDER), merged: lambda: forge.merges(OLDER)})

    assert _came(forge, clock) == pytest.approx(merged, abs=PAUSE)
    assert OLDER in forge.carry()


def test_a_holder_whose_checks_have_just_finished_is_not_passed() -> None:
    forge = Forge(reported={OLDER: PENDING})
    forge.label_pull(OLDER, turn.LABEL)
    finished = 2 * turn.GRACE
    merged = finished + turn.GRACE - 100

    def finishes() -> None:
        forge.reported[OLDER] = PASSED

    clock = Clock({finished: finishes, merged: lambda: forge.merges(OLDER)})

    assert _came(forge, clock) == pytest.approx(merged, abs=PAUSE)
    assert OLDER in forge.carry()


def test_a_holder_whose_checks_never_finish_is_passed_after_the_longest_round() -> None:
    forge = Forge(reported={OLDER: PENDING})
    forge.label_pull(OLDER, turn.LABEL)

    came = _came(forge, clock := Clock())

    assert clock.wait().round <= came <= clock.wait().round + 2 * PAUSE


def test_a_merge_whose_label_came_off_goes_to_the_end_of_the_queue() -> None:
    forge = Forge(reported={OLDER: PENDING, NEWER: PENDING})
    forge.label_pull(OLDER, turn.LABEL)

    def another_takes_its_place() -> None:
        forge.unlabel_pull(MINE, turn.LABEL)
        forge.label_pull(NEWER, turn.LABEL)

    clock = Clock({100: another_takes_its_place, 200: lambda: forge.merges(OLDER), 400: lambda: forge.merges(NEWER)})

    assert _came(forge, clock) == pytest.approx(400, abs=PAUSE)


def test_a_reading_of_the_queue_that_fails_is_made_again() -> None:
    forge = Forge(failing=2)

    assert _came(forge, Clock()) == 2 * PAUSE


def test_a_queue_that_cannot_be_read_ends_the_wait_for_the_turn() -> None:
    forge = Forge(failing=1000)

    with pytest.raises(ForgeError):
        _ = _came(forge, Clock())

    assert not forge.carry()


def test_a_termination_signal_takes_the_label_off() -> None:
    forge = Forge()

    with pytest.raises(SystemExit), turn.taken(forge, [MINE], Clock().wait()):
        assert forge.carry() == {MINE}
        os.kill(os.getpid(), signal.SIGTERM)

    assert not forge.carry()


def test_a_reading_that_fails_late_in_a_long_wait_is_made_again() -> None:
    forge = Forge(reported={OLDER: PENDING})
    forge.label_pull(OLDER, turn.LABEL)
    longest = Wait().round
    pushed, failed, merged = longest - 600, longest + 300, longest + 600

    def fails() -> None:
        forge.failing = 1

    clock = Clock({pushed: lambda: forge.pushes(OLDER), failed: fails, merged: lambda: forge.merges(OLDER)})

    assert _came(forge, clock) == pytest.approx(merged, abs=PAUSE)


def test_a_holder_passed_while_it_ran_stops_as_it_would_have() -> None:
    forge = Forge()

    class Stopped(Exception):
        pass

    with pytest.raises(Stopped), turn.taken(forge, [MINE], Clock().wait()):
        forge.unlabel_pull(MINE, turn.LABEL)
        raise Stopped


def test_a_merge_does_not_put_back_a_label_the_repository_lost() -> None:
    forge = Forge(reported={OLDER: PENDING})
    forge.label_pull(OLDER, turn.LABEL)

    def loses() -> None:
        forge.defined.discard(turn.LABEL)
        forge.carried.clear()

    assert _came(forge, Clock({300: loses})) == pytest.approx(300, abs=PAUSE)
    assert turn.LABEL not in forge.defined


def test_a_merge_of_several_has_the_turn_until_each_of_them_merged_or_was_left_out() -> None:
    forge = Forge()

    with turn.taken(forge, [NEWER, MINE], Clock().wait()) as held:
        held.leave(NEWER)
        assert forge.carry() == {MINE}
        waiting = Clock({300: lambda: forge.merges(MINE)})
        with turn.taken(forge, [OLDER], waiting.wait()):
            assert waiting.now == pytest.approx(300, abs=PAUSE)


def test_a_merge_of_several_that_stops_takes_every_label_off() -> None:
    forge = Forge()

    with pytest.raises(ForgeError), turn.taken(forge, [NEWER, MINE], Clock().wait()):
        raise ForgeError('the push failed')

    assert not forge.carry()


def test_a_merge_of_several_whose_first_label_came_off_in_the_wait_keeps_the_place_of_the_next() -> None:
    forge = Forge(reported={OLDER: PENDING})
    forge.label_pull(OLDER, turn.LABEL)
    clock = Clock({300: lambda: forge.unlabel_pull(NEWER, turn.LABEL), 600: lambda: forge.merges(OLDER)})

    with turn.taken(forge, [NEWER, MINE], clock.wait()):
        assert clock.now == pytest.approx(600, abs=PAUSE)
