"""The diff a reviewer reads, printed from the event log of the preview that planned it, with no second preview.

`pulumi replay-events update <log> --preview --diff` renders a log with the
code that renders a native `pulumi preview --diff`, and dials nothing. What it
prints is that preview's text under another opening line, its resources in the
order this preview planned them and its long values whole, where the preview's
own `--diff` cuts them unless it is given `--show-full-output`.

**The CLI cannot read back a secret it logged.** It logs the literal
`[secret]` as every secret's ciphertext, whatever the value, and takes that
for JSON when it reads the log. One value it cannot read empties the whole
map of inputs or outputs that holds it, with no word of it and an exit of 0
(`convertJSONStepEventStateMetadata`,
https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/backend/display/events.go#L599-L638).
So the log that is replayed is a copy in which each secret carries that same
literal as the value it reads (`_masked`), which is what a native preview
holds of a secret when it renders one, and nothing of what the log carried
for it. The copy is a file of this user's alone, beside the log.

**The diff is printed only once three things hold**, each against a fault of
its own:

-   **the log lost no event.** The CLI numbers each event, then drops one it
    fails to log and goes on, so a lost one is a gap in the numbers, and a
    log cut short has no summary (`_events`);
-   **the log and the preview's document name the same steps.** The log has
    steps that the engine keeps from every display and does not mark, such as
    a default provider's. The document has only what is displayed, so a step
    it does not name is left out of the copy. Where a release named a step
    otherwise in the two, that would leave out one a reviewer has to see;
-   **the CLI reads every event of the copy as the copy has it.**
    `replay-events --json` writes each event out again as it was read, so a
    property it dropped is missing there.

`show` refuses where one does not hold, and the caller previews again.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from kluster.lib import Refused, pulumi_engine, state_only
from kluster.scripts.stack_plan import preview

#: How long one reading of the log may take before it is stopped. It reads a
#: file and dials nothing, so this is a stop-loss, and small beside a preview's
#: (`preview.TIMEOUT`), which may still follow it.
TIMEOUT = 60

#: The events of a step that planning it writes.
STEP = (pulumi_engine.STEP_STARTED, pulumi_engine.STEP_OUTPUTS)

type Event = dict[str, object]


def show(stack: str, printed: str, events: Path, *, env: Mapping[str, str], cwd: Path | None) -> None:
    """Print the diff of `stack`'s plan from the document `printed` and the event log `events` of its preview.

    `env` is the one the preview logged its events under. Refuses, having
    printed no diff, where a step or a property would be missing from it, and
    refuses a replay that fails.
    """
    planned = {(step.op, step.urn) for step in state_only.read_steps(printed)}
    logged = [event for event in _events(events.read_text()) if all(_named(event, kind) <= planned for kind in STEP)]
    for kind in STEP:
        if not planned <= {named for event in logged for named in _named(event, kind)}:
            raise Refused('the event log and the document do not name the same steps')

    copy = events.with_name('replayed.jsonl')
    with open(os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
        file.writelines(json.dumps(event) + '\n' for event in logged)

    def replay(*options: str, captured: bool) -> str:
        status, out = preview.run(
            ['replay-events', 'update', str(copy), *options], env=env, cwd=cwd, captured=captured, timeout=TIMEOUT
        )
        if status != 0:
            raise Refused(f'`pulumi replay-events` failed (exit {status})')
        return out

    if _unstamped(_events(replay('--json', captured=True))) != _unstamped(logged):
        raise Refused('`pulumi replay-events` does not read every event as the event log has it')
    print(f'The plan of {stack}:', flush=True)
    _ = replay('--preview', '--diff', '--show-replacement-steps', captured=False)


def _events(log: str) -> list[Event]:
    """The events of `log`, masked. Refuses a log that lost one, or that was cut short."""
    events = [cast('Event', _masked(json.loads(line))) for line in log.split('\n') if line]
    if [event['sequence'] for event in events] != list(range(len(events))):
        raise Refused('the event log lost an event')
    if not any(pulumi_engine.SUMMARY in event for event in events):
        raise Refused('the event log ends before the preview summary, so it was cut short')
    return events


def _named(event: Event, kind: str) -> set[tuple[object, object]]:
    """The operation and the resource of the step that `event` is of, or nothing where it is no event of `kind`."""
    if (body := event.get(kind)) is None:
        return set()
    step = cast('Event', cast('Event', body)['metadata'])
    return {(step['op'], step['urn'])}


def _unstamped(events: Sequence[Event]) -> list[Event]:
    """`events` without what the CLI stamps on each as it writes it: its number and the time."""
    return [{key: value for key, value in event.items() if key not in ('sequence', 'timestamp')} for event in events]


def _masked(value: object) -> object:
    """`value` with every secret in it one that the CLI reads as `state_only.SECRET`, and nothing of what it carried."""
    if pulumi_engine.is_secret(value):
        return {
            pulumi_engine.SIGNATURE_KEY: pulumi_engine.SECRET_SIGNATURE,
            'plaintext': json.dumps(state_only.SECRET),
        }
    if isinstance(value, dict):
        return {key: _masked(inner) for key, inner in cast('Event', value).items()}
    if isinstance(value, list):
        return [_masked(inner) for inner in cast('list[object]', value)]
    return value
