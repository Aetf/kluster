"""The turn a merge takes at `main`, so that one merge at a time rebases, runs CI and lands (dispatch.md §2 rule 9).

The turn is `LABEL` on each pull request being merged, and the queue is the
open pull requests that carry it, in the order of the forge's label events.
The first holds the turn, and `taken` returns to its caller once that is one
of its own. Until then it reads the queue again every `Wait.queue`, and nothing
of its branches is touched.

A pull request that merged is open no longer, so its turn ends with no step
of the command's; `taken` takes the labels off where the command stops any
other way, a termination signal included. A holder that died leaves its labels
on, and a waiting merge passes it: it takes the label off the pull request at
the front once that one has stood there with one head for `GRACE` with no
check pending, or for `Wait.round` whatever its checks. Those clocks are the
waiting merge's own. So a merge of several labels first the one whose checks it
waits for, and takes the label off one it leaves out (`Turn.leave`), which
brings the next to the front.

**The turn guarantees nothing.** It saves runs of CI, and `main`'s protection
is what refuses a merge that `main` moved under. A label a reading missed, or
a holder passed while it was alive, costs one more round.
"""

from __future__ import annotations

import logging
import signal
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from types import FrameType
from typing import Protocol

from kluster import conventions

from .forge import Bucket, Carrier, Check, ForgeError, LabelEvent, PullRequest, Wait

log = logging.getLogger(__name__)

#: The label that is the turn.
LABEL = conventions.forge.MERGE_TURN.name

#: How long a holder may stand at the front with one head and no check pending
#: before a waiting merge passes it, in seconds. A live one pushes, or merges,
#: within a minute or two of either.
GRACE = 10 * 60


class TurnForge(Protocol):
    """The forge, as the turn needs it."""

    def pull_request(self, number: int) -> PullRequest: ...

    def defines_label(self, label: str) -> bool:
        """Whether the code repository has `label`."""
        ...

    def carriers(self, label: str) -> list[Carrier]:
        """The code repository's open pull requests that carry `label`, in no order."""
        ...

    def labeled(self, number: int, label: str) -> LabelEvent | None:
        """The latest event that put `label` on pull request `number`; None where the forge lists none."""
        ...

    def label_pull(self, number: int, label: str) -> None:
        """Put `label` on pull request `number`: no event where it is on already.

        The forge creates a label the repository does not have, so the caller
        asks `defines_label` first.
        """
        ...

    def unlabel_pull(self, number: int, label: str) -> None:
        """Take `label` off pull request `number`; a `ForgeError` where it is not on."""
        ...

    def checks(self, number: int) -> list[Check]:
        """Every check reported at the pull request's head, required or not; empty while none is."""
        ...


@dataclass
class Turn:
    """The turn a merge took, or none, where the repository has no label for one."""

    forge: TurnForge
    #: The pull requests that carry the label for it.
    carried: list[int]
    #: Whether it took one.
    took: bool

    def leave(self, number: int) -> None:
        """Take the label off pull request `number`, where this turn put it on."""
        if number not in self.carried:
            return
        self.carried.remove(number)
        log.info('taking `%s` off #%d', LABEL, number)
        try:
            self.forge.unlabel_pull(number, LABEL)
        except ForgeError as exc:
            log.warning(
                '`%s` is not on #%d, or did not come off it, and then the merge behind it passes it: %s',
                LABEL,
                number,
                exc,
            )


@contextmanager
def taken(forge: TurnForge, numbers: Sequence[int], wait: Wait) -> Generator[Turn]:
    """Hold one turn for the pull requests `numbers` while the body merges them, once those ahead of it are through.

    `numbers` opens with the one whose checks the body waits for, and the next
    is the one it waits for where it leaves that one out. Where the repository
    has no such label it takes no turn, at once and with nothing written. The
    body ends with each pull request merged or left (`Turn.leave`), or raises,
    which takes the labels off. So does a stop in the wait, which gives up
    their place in the queue. A termination signal raises in either case.
    """
    took = forge.defines_label(LABEL)
    turn = Turn(forge, list(numbers) if took else [], took)
    came = False
    before = signal.signal(signal.SIGTERM, _terminated)
    try:
        if took:
            for number in numbers:
                log.info('putting `%s` on #%d', LABEL, number)
                forge.label_pull(number, LABEL)
            _wait_for_turn(forge, numbers, wait)
        else:
            log.info('the repository has no label `%s`, so this merge takes no turn', LABEL)
        came = True
        yield turn
    except BaseException:
        if not came:
            log.warning("this merge stops before its turn came: run again, it waits at the queue's end")
        for number in list(turn.carried):
            turn.leave(number)
        raise
    finally:
        _ = signal.signal(signal.SIGTERM, before)


def _terminated(signum: int, frame: FrameType | None) -> None:
    """End the command as an exception does. A second signal is ignored, so that the label still comes off."""
    del frame
    _ = signal.signal(signum, signal.SIG_IGN)
    raise SystemExit(128 + signum)


@dataclass
class _Front:
    """The pull request at the front of the queue, and this merge's clocks on it."""

    number: int
    head: str
    #: Since when it has stood there with this head.
    since: float
    #: Since when it has stood there with this head and no check pending.
    quiet: float


def _wait_for_turn(forge: TurnForge, numbers: Sequence[int], wait: Wait) -> None:
    """Return once one of `numbers` is at the front of the queue, passing each holder at the front that died.

    A call the forge fails is logged and the queue read again, and once every
    reading has failed for `Wait.round` the failure is raised. Where the label
    came off every one of them, as another merge passing them takes it off, it
    goes on again, at the queue's end. Where none of them is open any longer,
    or the repository has lost the label, there is no turn to wait for, and it
    returns.
    """
    mine = ', '.join(f'#{number}' for number in numbers)
    events: dict[Carrier, LabelEvent] = {}
    front: _Front | None = None
    answered = wait.clock()
    while True:
        try:
            events = _events(forge, events)
            queue = sorted(events, key=lambda carrier: events[carrier])
            now = wait.clock()
            ahead = next((place for place, carrier in enumerate(queue) if carrier.number in numbers), None)
            if ahead == 0:
                log.info('the turn is that of %s', mine)
                return
            if ahead is None:
                standing = [number for number in numbers if forge.pull_request(number).state == 'OPEN']
                if not standing:
                    log.info('%s: open no longer, so this merge waits for no turn', mine)
                    return
                if not forge.defines_label(LABEL):
                    log.warning('the repository no longer has the label `%s`, so %s waits for no turn', LABEL, mine)
                    return
                log.warning(
                    '`%s` is on none of %s in this reading, or its event is not listed yet; putting it on, at the '
                    "queue's end where it came off",
                    LABEL,
                    mine,
                )
                for number in standing:
                    forge.label_pull(number, LABEL)
            else:
                first = queue[0]
                if front is None or (front.number, front.head) != (first.number, first.head):
                    front = _Front(first.number, first.head, since=now, quiet=now)
                    log.info(
                        '%s waits for its turn behind %s, with nothing pushed (usually 20 to 30 minutes for each merge)',
                        mine,
                        ', '.join(f'#{carrier.number}' for carrier in queue[:ahead]),
                    )
                if any(check.bucket is Bucket.PENDING for check in forge.checks(front.number)):
                    front.quiet = now
                if now - front.quiet >= GRACE or now - front.since >= wait.round:
                    log.warning(
                        'passing #%d, at the front for %.0f minutes at %s without merging: taking `%s` off it',
                        front.number,
                        (now - front.since) / 60,
                        front.head[:12],
                        LABEL,
                    )
                    forge.unlabel_pull(front.number, LABEL)
            answered = now
        except ForgeError as exc:
            if wait.clock() - answered >= wait.round:
                raise
            log.warning('a call in the wait for the turn of %s failed, reading the queue again: %s', mine, exc)
        wait.sleep(wait.queue)


def _events(forge: TurnForge, known: dict[Carrier, LabelEvent]) -> dict[Carrier, LabelEvent]:
    """Each pull request in the queue with the event that put it there.

    One the forge has not changed since `known` was read is taken from there,
    so that a waiting merge spends one call a reading on the queue and not
    one for each pull request in it. One whose event the forge does not list
    yet is left to the next reading.
    """
    events = (
        (carrier, known.get(carrier) or forge.labeled(carrier.number, LABEL)) for carrier in forge.carriers(LABEL)
    )
    return {carrier: event for carrier, event in events if event is not None}
