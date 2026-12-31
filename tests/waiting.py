"""How a case waits on something real: for its condition, and never for a duration (docs/framework/testing.md §7, item 5).

`until` reads until the condition holds, and fails naming it at a
stop-loss. `turn` is one turn of the event loop.
"""

import asyncio
import time
from collections.abc import Callable

#: The pause between two readings, in seconds: how soon a case goes on, and nothing it finds.
PAUSE = 0.02


def until[T](
    read: Callable[[], T],
    what: str,
    *,
    within: float,
    holds: Callable[[T], object] = bool,
    explain: Callable[[], str] | None = None,
) -> T:
    """Read until `holds` of what was read, by default until that is true, and return it; fail naming `what` at the stop-loss.

    `what` says the condition as a clause: `the store listens`. `within`, in
    seconds, is the stop-loss, set several times above the worst measured. A
    reading the condition holds of is returned however late it came, so the
    stop-loss decides nothing but when to give up. The failure shows the last
    reading, and carries as a note what `explain` says at that moment.

    What `read` raises ends the wait. So a `read` that finds the process it
    asks ended fails there, saying so, rather than at the stop-loss.
    """
    stop_loss = time.monotonic() + within  # noqa: TID251 -- hang guard: the deadline of a poll
    while not holds(found := read()):
        if time.monotonic() >= stop_loss:  # noqa: TID251 -- hang guard: the deadline of a poll
            failure = AssertionError(f'not within {within:g} s: {what}; the last reading: {found!r}')
            if explain is not None:
                failure.add_note(explain())
            raise failure
        time.sleep(PAUSE)  # noqa: TID251 -- the pause between two polls of something real
    return found


async def turn() -> None:
    """Yield to the event loop exactly once: it runs what is ready, and no time is waited."""
    await asyncio.sleep(0)  # noqa: TID251 -- a turn of the loop, which waits on no clock
