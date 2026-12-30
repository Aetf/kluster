"""A `threading.Timer` stand-in that fires only when a test drives its callback.

Replaces `threading.Timer` in cases that exercise timeout and cancellation paths
deterministically without waiting on the wall clock (framework/testing.md §7,
item 5).
"""

from __future__ import annotations

from collections.abc import Callable

import pytest


class DormantTimer:
    """A `threading.Timer` stand-in that records its callback and fires only when driven."""

    def __init__(self, interval: float, callback: Callable[[], None]) -> None:
        self.interval = interval
        self.callback = callback
        self.daemon = False
        self.started = False
        self.cancelled = False

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True


def install(monkeypatch: pytest.MonkeyPatch, target: object, attr: str = 'Timer') -> list[DormantTimer]:
    """Replace `target.<attr>` with a `DormantTimer` factory, returning the list of created timers."""
    timers: list[DormantTimer] = []

    def make(interval: float, callback: Callable[[], None]) -> DormantTimer:
        timer = DormantTimer(interval, callback)
        timers.append(timer)
        return timer

    monkeypatch.setattr(target, attr, make)
    return timers
