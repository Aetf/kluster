"""The event log of one run of the pinned `pulumi`, read whole or refused.

**The log says itself whether it is whole.** The CLI numbers each event, then
drops one it fails to log and goes on, so a lost one is a gap in the numbers;
and the engine's summary comes after the last step, so a log cut short has
none.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from kluster.lib import Refused, pulumi_engine

type Event = dict[str, object]


@dataclass(frozen=True)
class Step:
    """What one event says of one step: its operation, its resource, and the resource's state on each side it has one."""

    op: str
    urn: str
    old: Mapping[str, object] | None
    new: Mapping[str, object] | None

    @property
    def types(self) -> list[str]:
        """The type tokens of the resource's URN: its outermost component's first, its own last."""
        return self.urn.split('::')[2].split('$')


def read(log: str) -> list[Event]:
    """The events of `log`, one JSON object to a line. Refuses a log that lost one, or that was cut short."""
    events = [cast('Event', json.loads(line)) for line in log.split('\n') if line]
    if [event['sequence'] for event in events] != list(range(len(events))):
        raise Refused('the event log lost an event')
    if not any(pulumi_engine.SUMMARY in event for event in events):
        raise Refused('the event log ends before the summary, so it was cut short')
    return events


def steps(events: Sequence[Event], *kinds: str) -> list[Step]:
    """The step on a resource of each event of `kinds`, in the order of the log.

    The one step that is of no resource, `pulumi_engine.EXTEND_PARAMETERIZE`, is
    passed over. Refuses any other that names no operation or no resource.
    """
    found: list[Step] = []
    for event in events:
        for kind in kinds:
            if (body := event.get(kind)) is None:
                continue
            metadata = cast('Event', cast('Event', body)['metadata'])
            op, urn = metadata.get('op'), metadata.get('urn')
            if op == pulumi_engine.EXTEND_PARAMETERIZE and urn == '':
                continue
            if not isinstance(op, str) or not isinstance(urn, str) or len(urn.split('::')) < 4:
                raise Refused(f'an event of the kind {kind} does not say what it does to which resource')
            found.append(Step(op=op, urn=urn, old=_side(metadata, 'old'), new=_side(metadata, 'new')))
    return found


def _side(metadata: Event, side: str) -> Event | None:
    state = metadata.get(side)
    if state is not None and not isinstance(state, dict):
        raise Refused(f'the {side} state of {metadata["urn"]} in the event log is no object')
    return cast('Event | None', state)
