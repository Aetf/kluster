"""What a refreshed preview planned, read from `pulumi preview --json`'s streamed events, and printed.

The driver runs the preview (`driver.Run`) and acts on what it planned; the
`state-backend` stack's gate reads its steps, the outputs its refresh read,
and the engine's diagnostics (`appliance`). Both read the one `Preview` this
module makes of the events. A preview that failed planned nothing to read,
and its events are read for why (`show_failure`).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from kluster.lib import Refused, pulumi_engine

#: The step operations that change nothing: the engine's own `HasChanges` in
#: `pkg/engine/update.go` counts every operation in a summary but these. A
#: refresh's own steps are not in the summary at all.
NO_CHANGE = frozenset({'same', 'read', 'discard', 'read-replacement'})

#: The delete of a replaced resource's old copy, which no summary counts. The
#: engine counts a step only where its `Logical` is true
#: (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/engine/update.go#L1682-L1704),
#: and of a replacement's steps that is the `replace` alone: this delete's is
#: false (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/deploy/step.go#L718).
#: A replacement cut between its create and this delete leaves the old copy in
#: the state, marked for deletion, and the next run plans the delete with no
#: `replace` beside it
#: (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/deploy/step_generator.go#L2525-L2577),
#: so a preview that plans nothing else counts no change.
OLD_COPY_DELETE = 'delete-replaced'

#: The operations whose outputs are what the provider answers now: a refresh's
#: read of a resource the state holds, and an import's of one it does not. Each
#: is on the step's `resOutputsEvent`, which a preview emits for every step once
#: it has applied (`previewActions.OnResourceStepPost`, pkg/engine/update.go at
#: 3.267.0); an import's `resourcePreEvent` comes before its read and carries no
#: outputs (`ImportStep.Apply`, pkg/resource/deploy/step.go).
READS = frozenset({'refresh', 'import', 'import-replacement'})


@dataclass(frozen=True)
class Step:
    """One step a preview planned, as its engine event records it."""

    op: str
    urn: str
    type: str
    #: The resource's state before the step and after it:
    #: `apitype.StepEventStateMetadata`, whose `inputs` and `outputs` are the
    #: resource's own. Empty where the step has no such side, as a create has
    #: no state before it.
    old: Mapping[str, Any] = field(default_factory=dict[str, Any])
    new: Mapping[str, Any] = field(default_factory=dict[str, Any])
    #: The top-level properties the provider names as different.
    diffs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Preview:
    """What a refreshed preview planned, read from its engine events."""

    #: The summary's count of steps by operation.
    changes: Mapping[str, int]
    #: Every step the preview planned, in the order it planned them.
    details: tuple[Step, ...] = ()
    #: What the refresh, or an import, read of each resource, by URN: its
    #: outputs as the provider answers them now.
    read: Mapping[str, Mapping[str, object]] = field(default_factory=dict[str, Mapping[str, object]])
    #: The stack's outputs as the program computes them.
    stack_outputs: Mapping[str, object] = field(default_factory=dict[str, object])
    #: What the engine reported beside the steps, each message with the URN it
    #: is about, empty for none (`_diagnostic`).
    diagnostics: tuple[tuple[str, str], ...] = ()

    @property
    def stepped(self) -> bool:
        """Whether the preview plans a step that changes something: one the engine's `HasChanges` counts, or an `OLD_COPY_DELETE`."""
        return _counts_a_change(self.changes) or any(step.op == OLD_COPY_DELETE for step in self.details)


def _counts_a_change(changes: Mapping[str, int]) -> bool:
    """The engine's own `HasChanges` over a summary's counts."""
    return any(count for op, count in changes.items() if op not in NO_CHANGE)


def _diagnostic(event: Mapping[str, Any]) -> tuple[str, str] | None:
    """The message `event` reports, as `pulumi` words it, after the URN it is about, empty for none; `None` where it reports none.

    A debug message is none, nor is an ephemeral one, a status `pulumi` shows
    while a step runs: the preview's JSON document leaves the same two out
    (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/backend/display/json.go#L190-L204).
    What `pulumi` words is the severity's prefix and the message. A secret in
    either stands as it does in `pulumi`'s own display, hidden only where
    framework/pulumi.md §5.2 says the engine hides one.
    """
    reported = cast('dict[str, Any] | None', event.get('diagnosticEvent'))
    if reported is None or reported.get('severity') == 'debug' or reported.get('ephemeral'):
        return None
    message = f'{reported.get("prefix", "")}{reported.get("message", "")}'
    return str(reported.get('urn') or ''), message.rstrip()


def read_preview(printed: str) -> Preview:
    """The preview recorded in `pulumi preview --json`'s streamed events, one JSON object per line.

    **It fails closed.** "Nothing planned" is the one wrong answer that stays
    quiet, so every way the events can stop saying what was planned is
    a `Refused` rather than an empty plan: a line that is not an event, no
    summary (`pulumi` writes one at the end of every preview that ran), a
    summary with no count of steps or one that counts none (a real preview
    counts the stack itself), and a summary that counts no change while a
    step event names one other than an `OLD_COPY_DELETE`, which no summary
    counts.
    """
    details: list[Step] = []
    read: dict[str, Mapping[str, object]] = {}
    stack_outputs: dict[str, object] = {}
    diagnostics: list[tuple[str, str]] = []
    summary: object = None
    for number, line in enumerate(printed.splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = cast('dict[str, Any]', json.loads(line))
        except ValueError as exc:
            raise Refused(
                f'line {number} of the preview is not an engine event, so what it planned is unknown'
            ) from exc
        if (pre := event.get('resourcePreEvent')) is not None:
            metadata = cast('dict[str, Any]', pre.get('metadata') or {})
            if metadata.get('op') != 'refresh':
                details.append(
                    Step(
                        op=str(metadata.get('op')),
                        urn=str(metadata.get('urn')),
                        type=str(metadata.get('type')),
                        old=cast('dict[str, Any]', metadata.get('old') or {}),
                        new=cast('dict[str, Any]', metadata.get('new') or {}),
                        diffs=tuple(str(key) for key in cast('list[object]', metadata.get('diffs') or [])),
                    )
                )
        if (done := event.get('resOutputsEvent')) is not None:
            metadata = cast('dict[str, Any]', done.get('metadata') or {})
            if metadata.get('type') == pulumi_engine.STACK_TYPE and metadata.get('op') != 'refresh':
                new = cast('dict[str, Any]', metadata.get('new') or {})
                stack_outputs = dict(cast('dict[str, object]', new.get('outputs') or {}))
            elif metadata.get('op') in READS:
                new = cast('dict[str, Any]', metadata.get('new') or {})
                read[str(metadata.get('urn'))] = cast('dict[str, object]', new.get('outputs') or {})
        if (diagnostic := _diagnostic(event)) is not None:
            diagnostics.append(diagnostic)
        if (ended := event.get('summaryEvent')) is not None:
            summary = cast('dict[str, Any]', ended).get('resourceChanges')
    if summary is None:
        raise Refused('the preview recorded no summary of its steps, so what it planned is unknown')
    if not isinstance(summary, dict) or not all(
        isinstance(count, int) for count in cast('dict[str, object]', summary).values()
    ):
        raise Refused(f'the preview summarized its steps as {summary!r}, which is not a count by operation')
    changes = cast('dict[str, int]', summary)
    if sum(changes.values()) == 0:
        raise Refused('the preview counted no step at all, not even the stack, so what it planned is unknown')
    changing = [step for step in details if step.op not in NO_CHANGE and step.op != OLD_COPY_DELETE]
    if changing and not _counts_a_change(changes):
        raise Refused(f'the preview names {len(changing)} changing steps and its summary counts none')
    return Preview(
        changes=changes,
        details=tuple(details),
        read=read,
        stack_outputs=stack_outputs,
        diagnostics=tuple(diagnostics),
    )


def show(preview: Preview) -> None:
    """Print what the refreshed `preview` planned: the engine's messages, each changing step, and the count."""
    for diagnostic in preview.diagnostics:
        _show(diagnostic)
    for step in preview.details:
        if step.op not in NO_CHANGE:
            print(f'  {step.op:>20}  {step.urn}')
    print('  ' + ', '.join(f'{count} {op}' for op, count in sorted(preview.changes.items())), flush=True)


def show_failure(printed: str) -> None:
    """Print why a preview failed: each message among the events it `printed`, in the order the engine reported them.

    Every message is shown, and not the errors alone: where the language host
    cannot start the program, the error says only that it exited, and the
    cause is in what it wrote to its standard error, which the engine reports
    as messages of a lesser severity. A line that is no event is passed over,
    as the last one of a killed run can be: the caller refuses the run
    whatever is shown here.
    """
    for line in printed.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and (diagnostic := _diagnostic(cast('dict[str, Any]', event))) is not None:
            _show(diagnostic)


def _show(diagnostic: tuple[str, str]) -> None:
    urn, message = diagnostic
    print(f'{urn}: {message}' if urn else message, flush=True)
