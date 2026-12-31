"""What an `up` would write that its preview plans no step for: the JSON preview, and its reading field by field.

A preview's own exit counts only steps, and an `up` that creates, updates,
replaces and deletes nothing still writes the state the program registers:
a resource option moved on a `same` step -- `protect`, `retainOnDelete`,
`dependsOn`, an alias -- and an output a resource registers, a component's
as well as the stack's. Upstream calls these state-only changes. An
unrefreshed **JSON preview** reads them (`arguments`, `ENVIRONMENT`):
`pulumi preview --json --show-sames --show-replacement-steps
--expect-no-changes --event-log <file>`, with no refresh, the caller adding
the stack in its own form and running it through its own runner. `answer` reads what it recorded: the fields an `up` writes
with no step (`Fields`, none being the answer that it writes nothing), or a
step that would change a resource (`Stepped`): one the preview refused with
`REFUSED`, or one its exit does not count. Any other exit is `Failed`,
carrying the diagnostics its document records, and a document or an event
log that does not say is `Unreadable`.

**The delete of a replaced resource's old copy is such an uncounted step**:
an exit counts what the engine's summary does, and no summary counts that
delete (`pulumi_engine.OLD_COPY_DELETE`, which says when a preview plans it
alone). The document lists it only under `--show-replacement-steps`. So a
step of the document is judged by its operation, and is one that would change
a resource unless it is in `CHANGES_NO_RESOURCE`.

Two surfaces of that one preview carry the fields, and neither carries all
of them:

-   **The JSON document** (`--json --show-sames`) has a step per resource
    with the whole state before it and after it, `oldState` and `newState`,
    every option field included. Its outputs are not there: the digest takes
    an outputs event only for a refresh.
-   **The engine's event log** (`--event-log`) has, in the last
    `resOutputsEvent` of each resource, the outputs it held and the ones it
    registers, a stack's and a component's included.

**The comparison is a definition, not a list of options.** Every field of a
step's new state is compared with the same field of its old state, except the
fields a `same` step does not take from the program (`EXCLUDED`), and every
non-default-provider resource's old and new outputs are compared. The
exclusions are the enumerated side, so a field a later release adds to the
state is compared by default, and the answer errs toward an `up` rather than
away from one. The lists of a state that hold sets compare by their members
(`kluster.lib.dependency_sets`). **Default-provider outputs are skipped**
(`default_provider`): Pulumi mirrors project-level `Pulumi.yaml` `config:`
entries into engine-managed default providers such as `pulumi:providers:pulumi-python::default`, which
hold no user-registered stack, component or resource output; explicit
providers declared by the program remain fully compared.

**The one change it does not see** is a secret an `up` writes with no
step -- in practice an output the stack or a component registers -- whose
value alone changed: both surfaces carry it as the same placeholder before
and after, so it compares equal, and `pulumi up` is what writes that secret.
A secret input is not that change: the provider, or for a component the
engine, compares its plaintext, and a change to its value alone is a step. The
one input that is, is a dynamic resource's pickled provider, `__provider`: a
provider whose `diff` names what it compares leaves it out, and it moves with
the interpreter's pickle protocol (framework/pulumi.md §5.3 E16).

**A value prints as the CLI serialized it**, and the CLI serializes a secret
as the literal `SECRET` unless it is asked to show secrets, which nothing
here asks. A secret in the event log is an object carrying the secret
signature (`pulumi_engine.SECRET_SIGNATURE`), and it prints as `SECRET`
whatever it holds beside the signature.

**So nothing unattended goes by this reading.** The operator driver does,
whose caller is an operator with `operator-stack <stack> pulumi up` at hand
(framework/pulumi.md §3.3). The deploy chain runs the `up` of every plan that
changes no resource, and asks nothing of what it would write
(framework/ci.md §3).

**This module is a layer that stands in for a flag the CLI does not have**
(style/README.md, "A workaround for an upstream defect is a layer of its
own"). Its one caller is the operator driver
(`kluster.scripts.operator_stack.driver`), which runs this preview as its
second, after a refreshed one. **The layer is the reading of this JSON
preview, not the preview**: whatever reads its document or its event log,
or exists only so that they can be read. Today that is:

-   this module, but for `REFUSED`, `CHANGES_NO_RESOURCE` and
    `default_provider`, which `stack-plan` reads as well
    (`kluster.scripts.stack_plan`) and which move there;
-   in `src/kluster/scripts/operator_stack/driver.py`, how `Run._unrefreshed`
    reads the preview: the document and the event log, the temporary
    directory that holds the log, the section it prints, and the refusal
    only that reading makes, of a document or an event log that does not
    say what an `up` writes (`Unreadable`, refused with the stack named);
    and the sentences that say so in
    the docstrings of the module, `Pulumi` (why the preview is given no
    `doing`), `Run.plan`, `Run.up` and `Run._unrefreshed`;
-   `src/kluster/scripts/operator_stack/progress.py`'s paragraph on why
    that preview is announced and not narrated;
-   `tests/test_state_only.py`; in `tests/test_stack_plan_engine.py`,
    `Engine.written` with the cases that read it, and the tripwire; and in
    `tests/test_operator_stack.py` the fake-`pulumi` cases of the second
    preview's fields and of the refusals only its reading makes, the case
    that holds the preview is given no `doing`
    (`test_the_preview_without_a_refresh_is_given_no_progress_of_its_own`),
    the `pulumi_engine.DEBUG_COMMANDS_ENV` entry of `SET_BY_THE_DRIVER`, the
    fake's support for them (`Unrefreshed`, `SUMMARY`, the `--refresh` dispatch in
    `FakePulumi.events` and `FakePulumi._without_refresh`,
    `FakePulumi.previewed_without_refresh`), the pass-through of a
    document in `AsTheBox.events`, and the section assertion of the
    real-engine case `test_a_real_change_no_step_carries_is_planned_shown_and_applied`;
-   the sentences of framework/testing.md §8 on what the engine module holds
    of this reading, and those of framework/pulumi.md §3.3 on how the second
    preview is read.

**The driver's second preview itself is the driver's own and outlives the
layer**: the preview without a refresh, made where the refreshed one plans
no step (`Run.plan`, `Run.up`), `preview.Preview.stepped`, the verdict that combines
the two, the driver's refusal of a failed exit, and the rule framework/pulumi.md §3.3
states, that a value only the refresh moved is not planned on its own.

**It is removed when the pinned CLI offers a preview whose exit status
counts state-only and output-only changes.**

-   Where that is `--expect-no-changes` itself counting them
    (pulumi/pulumi#5087): the driver's preview without a refresh becomes
    `pulumi preview --expect-no-changes`, whose 7 then says an `up` would
    write, a step or state alone. The refreshed preview is not given the
    flag: it compares the program with the state after the refresh, where an
    output the refresh moved differs, and the driver does not plan that
    (framework/pulumi.md §3.3). `stack-plan` then drops the flag, since the
    CLI saves no plan where the flag refuses one, and reads the steps off
    the saved plan, which its guard does already.
-   Where it is a new flag (pulumi/pulumi#25303's `--detailed-exitcode`):
    the same for the driver, with that flag in place of
    `--expect-no-changes`, and nothing for `stack-plan`.

**Neither route reads a left-over old copy's delete**, which is a step and no
state-only change: that is `stack-plan`'s guard's to see
(`kluster.scripts.stack_plan.guard`), and the driver's own count's.

**The tripwire is the first route's**: `tests/test_stack_plan_engine.py`'s
`test_the_bare_preview_still_exits_0_on_a_change_no_step_carries` runs the
very command the driver's unrefreshed preview becomes, and is red, for each
change it lists, once the pinned preview refuses that change, so the pin
bump that brings the fix fails on it. It cannot see the second route: a new
flag changes no exit that exists today, so that half of the condition
stands in this docstring alone, where a pin bump's reviewer reads it.

**Deleting the layer**, on the bump that meets the condition:

-   **deletes** this module, `tests/test_state_only.py`, the engine module's
    cases named above, the driver's
    fake-`pulumi` cases of the second preview's fields and of the refusals
    only its reading makes, with `Unrefreshed` and `SUMMARY`, the case that
    holds the preview is given no `doing`, the
    `pulumi_engine.DEBUG_COMMANDS_ENV` entry of `SET_BY_THE_DRIVER`, and
    `progress.py`'s paragraph on the preview's narration;
-   **rewrites** `Run._unrefreshed`, to run `pulumi preview
    --expect-no-changes` with no refresh and read 0, 7 or anything else,
    and its refusal of a failed exit; the refusal case of a failed exit; the
    sentences of the driver's docstrings named
    above; `FakePulumi.events`, `_without_refresh` and
    `previewed_without_refresh`, to answer that preview by its exit alone;
    `AsTheBox.events`; the real-engine case's section assertion, to the
    plan the CLI then prints; and the sentences of pulumi.md §3.3 and of
    testing.md §8 named above;
-   **leaves untouched** `kluster.lib.dependency_sets`, which the
    checkpoint's comparison of two deployments reads as well; the driver's
    two previews, `preview.Preview.stepped`, the calls in `Run.plan` and `Run.up`
    and the verdict they combine, the rule of pulumi.md §3.3, the driver's
    exit table and its question, its `up --refresh --yes --skip-preview`,
    the deploy chain, and the real-engine cases' verdicts, which hold what
    the driver plans and applies and not how it learns of it.

What an operator is shown for a plan that changes no resource after the
removal is what the CLI then reports: the per-field section goes with the
layer.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast, final

from kluster.lib import Refused, pulumi_engine
from kluster.lib.dependency_sets import by_members

#: The fields of a resource's state that an `up` of a `same` step does not
#: take from the program: where its registration sits
#: (`pulumi_engine.POSITIONS`), and `id` and `outputs`, which are copied from
#: the old state when the step applies (`SameStep.Apply`,
#: pkg/resource/deploy/step.go). Every other field is compared.
EXCLUDED = pulumi_engine.POSITIONS | {'id', 'outputs'}

#: How the CLI prints a secret it is not asked to show.
SECRET = '[secret]'


@final
class _Absent:
    """A field one side of a comparison does not have, which is not the same as one holding `null`."""

    def __repr__(self) -> str:
        return 'absent'


ABSENT = _Absent()


class Unreadable(Refused):
    """The preview's document or its event log does not say what an `up` would write."""


@dataclass(frozen=True)
class States:
    """One step of the JSON preview: its operation, and a resource's state before the step and after it."""

    op: str
    urn: str
    old: Mapping[str, object]
    new: Mapping[str, object]


@dataclass(frozen=True)
class Outputs:
    """A resource's outputs before and after, as its last `resOutputsEvent` records them; none on a side with no state."""

    urn: str
    old: Mapping[str, object]
    new: Mapping[str, object]


@dataclass(frozen=True)
class Change:
    """One field an `up` would rewrite: a field of the state, or one key of a map field, by its dotted path."""

    urn: str
    field: str
    old: object
    new: object

    def __str__(self) -> str:
        return f'{self.field}: {shown(self.old)} -> {shown(self.new)}'


def shown(value: object) -> str:
    """`value` as a line of the plan prints it: JSON, with a secret as `SECRET` and a missing field as `absent`."""
    if value is ABSENT:
        return 'absent'
    return json.dumps(_masked(value), sort_keys=True, ensure_ascii=False)


def read_steps(printed: str) -> list[States]:
    """The steps of `pulumi preview --json --show-sames`'s document, each with its two states.

    A step with no state on one side -- a create, a delete -- has an empty one
    there, so every field it has on the other side is a change. A step with
    neither is unreadable: the CLI leaves out a side it fails to serialize.
    """
    try:
        document = json.loads(printed)
    except ValueError as exc:
        raise Unreadable(f'the document is not JSON: {exc}') from exc
    if not isinstance(document, dict):
        raise Unreadable('the document is not an object of steps')
    steps = cast('dict[str, object]', document).get('steps')
    if not isinstance(steps, list):
        raise Unreadable('the document records no list of steps')
    read: list[States] = []
    for number, step in enumerate(cast('list[object]', steps), 1):
        if not isinstance(step, dict):
            raise Unreadable(f'step {number} of the document is not an object')
        entry = cast('dict[str, object]', step)
        urn = entry.get('urn')
        if not isinstance(urn, str):
            raise Unreadable(f'step {number} of the document names no resource')
        op = entry.get('op')
        if not isinstance(op, str):
            raise Unreadable(f'step {number} of the document, {urn}, names no operation')
        if entry.get('oldState') is None and entry.get('newState') is None:
            raise Unreadable(f'step {number} of the document, {urn}, carries neither state')
        read.append(States(op=op, urn=urn, old=_state(entry, 'oldState', urn), new=_state(entry, 'newState', urn)))
    return read


def _state(step: Mapping[str, object], side: str, urn: str) -> Mapping[str, object]:
    state = step.get(side)
    if state is None:
        return {}
    if not isinstance(state, dict):
        raise Unreadable(f'the {side} of {urn} in the document is not an object')
    return cast('dict[str, object]', state)


def read_outputs(log: str) -> list[Outputs]:
    """Each resource's outputs from the event log, one JSON event per line, as its last `resOutputsEvent` has them.

    A resource has an outputs event when it registers and another when its
    outputs are registered, so the last is the one that holds what the
    program registers. A log that ends before the preview's summary was cut
    short, and what it would have said is unknown.
    """
    last: dict[str, Outputs] = {}
    summarized = False
    for number, line in enumerate(log.splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError as exc:
            raise Unreadable(f'line {number} of the event log is not an engine event: {exc}') from exc
        if not isinstance(event, dict):
            raise Unreadable(f'line {number} of the event log is not an engine event')
        entry = cast('dict[str, Any]', event)
        summarized = summarized or pulumi_engine.SUMMARY in entry
        if (done := entry.get(pulumi_engine.STEP_OUTPUTS)) is None:
            continue
        metadata = cast('object', cast('dict[str, Any]', done).get('metadata') if isinstance(done, dict) else None)
        if not isinstance(metadata, dict):
            raise Unreadable(f'the outputs event on line {number} of the event log carries no step')
        step = cast('dict[str, object]', metadata)
        urn = step.get('urn')
        if not isinstance(urn, str):
            raise Unreadable(f'the outputs event on line {number} of the event log names no resource')
        last.pop(urn, None)
        last[urn] = Outputs(urn=urn, old=_outputs(step, 'old', number), new=_outputs(step, 'new', number))
    if not summarized:
        raise Unreadable('the event log ends before the preview summary, so it was cut short')
    return list(last.values())


def _outputs(step: Mapping[str, object], side: str, number: int) -> Mapping[str, object]:
    state = step.get(side)
    if state is None:
        return {}
    if not isinstance(state, dict):
        raise Unreadable(f'the {side} state of the outputs event on line {number} of the event log is not an object')
    outputs = cast('dict[str, object]', state).get('outputs')
    if outputs is None:
        return {}
    if not isinstance(outputs, dict):
        raise Unreadable(f'the {side} outputs on line {number} of the event log are not an object')
    return cast('dict[str, object]', outputs)


def default_provider(urn: str) -> bool:
    """The engine's own reading, by type and name (`IsDefaultProvider`, sdk/go/common/providers/reference.go)."""
    parts = urn.split('::', 3)
    return len(parts) == 4 and parts[2].startswith('pulumi:providers:') and parts[3].startswith('default')


def changes(steps: list[States], outputs: list[Outputs]) -> list[Change]:
    """Every field an `up` would rewrite, grouped by resource: the steps' order first, then the outputs'.

    Every step's resource has an outputs event: the engine writes one after
    each step it completes, and the logger drops an event it fails to write
    and goes on, so a resource without one is a log that lost it. Default
    providers' outputs are skipped: Pulumi mirrors project-level `Pulumi.yaml`
    `config:` entries into engine-managed default providers such as
    `pulumi:providers:pulumi-python::default`, never user-registered outputs.
    """
    unrecorded = [step.urn for step in steps if step.urn not in {resource.urn for resource in outputs}]
    if unrecorded:
        raise Unreadable(f'the event log has no outputs event for {", ".join(unrecorded)}')
    grouped: dict[str, list[Change]] = {}
    for step in steps:
        grouped.setdefault(step.urn, []).extend(
            _fields(step.urn, '', by_members(step.old), by_members(step.new), skip=EXCLUDED)
        )
    for resource in outputs:
        if default_provider(resource.urn):
            continue
        grouped.setdefault(resource.urn, []).extend(
            _fields(resource.urn, 'outputs.', resource.old, resource.new, skip=frozenset())
        )
    return [change for found in grouped.values() for change in found]


def _fields(
    urn: str, prefix: str, old: Mapping[str, object], new: Mapping[str, object], *, skip: frozenset[str]
) -> Iterator[Change]:
    """The keys of `old` and `new` whose values differ, a map value opened one level so the change names its key."""
    for key in sorted(old.keys() | new.keys()):
        if key in skip:
            continue
        before, after = old.get(key, ABSENT), new.get(key, ABSENT)
        if _same(before, after):
            continue
        if _map_or_absent(before) and _map_or_absent(after) and not (before is ABSENT and after is ABSENT):
            inner_old = {} if isinstance(before, _Absent) else cast('dict[str, object]', before)
            inner_new = {} if isinstance(after, _Absent) else cast('dict[str, object]', after)
            for inner in sorted(inner_old.keys() | inner_new.keys()):
                was, now = inner_old.get(inner, ABSENT), inner_new.get(inner, ABSENT)
                if not _same(was, now):
                    yield Change(urn=urn, field=f'{prefix}{key}.{inner}', old=was, new=now)
        else:
            yield Change(urn=urn, field=f'{prefix}{key}', old=before, new=after)


def _map_or_absent(value: object) -> bool:
    """Absent, or a map of keys: not a secret, an asset or an archive, which are values whole."""
    return value is ABSENT or (isinstance(value, dict) and pulumi_engine.SIGNATURE_KEY not in value)


def _same(before: object, after: object) -> bool:
    """Equal as JSON, where `true` is not `1`: Python's own equality would call those the same."""
    if before is ABSENT or after is ABSENT:
        return before is after
    return json.dumps(before, sort_keys=True) == json.dumps(after, sort_keys=True)


def _masked(value: object) -> object:
    """`value` with every secret in it replaced by `SECRET`."""
    if isinstance(value, dict):
        entry = cast('dict[str, object]', value)
        if pulumi_engine.is_secret(entry):
            return SECRET
        return {key: _masked(inner) for key, inner in entry.items()}
    if isinstance(value, list):
        return [_masked(inner) for inner in cast('list[object]', value)]
    return value


def section(stack: str, found: Sequence[Change]) -> str:
    """The plan's own section for a plan that changes no resource and rewrites state: each field, under its resource."""
    lines = [f"An `up` of {stack} changes no resource. It rewrites these fields of the stack's state:", '']
    urn = None
    for change in found:
        if change.urn != urn:
            urn = change.urn
            lines.append(f'  {urn}')
        lines.append(f'      {change}')
    return '\n'.join(lines)


#: The CLI's exit when `--expect-no-changes` refuses the steps a preview
#: planned (`ExitNoChanges`, sdk/go/common/util/cmdutil/exit.go).
REFUSED = 7

#: The operations of a step that ask no provider to create, update or delete
#: anything (`StepOp`, pkg/resource/deploy/step.go at 3.281.0): one that
#: leaves its resource as it is, the two that only read one, and the three
#: that only drop an entry from the state -- of a resource the program read
#: and does not own, of such a resource's old copy, and of one whose
#: replacement deleted it and never created the new one. Three more ask for no
#: such change and are left out: `read-replacement` marks a resource the stack
#: owns for the delete that follows it, and `import` and `import-replacement`
#: take one under the stack's management. An operation a later
#: release adds is not here, so it reads as one that changes a resource.
CHANGES_NO_RESOURCE = frozenset(
    {pulumi_engine.SAME, 'read', 'refresh', 'discard', 'discard-replaced', 'remove-pending-replace'}
)

#: What a preview that writes an event log needs in its environment: the
#: variable that makes the CLI take `--event-log`.
ENVIRONMENT = {pulumi_engine.DEBUG_COMMANDS_ENV: 'true'}


def arguments(events: Path) -> list[str]:
    """The JSON preview's arguments, its event log written to `events`; the caller adds the stack.

    It refreshes nothing: the comparison is the program's registration
    against the state the backend holds. `--show-sames` puts every resource's
    step, `same` ones included, in the document, and `--show-replacement-steps`
    the steps of a replacement beside its `replace`.
    """
    return [
        'preview',
        '--json',
        '--show-sames',
        '--show-replacement-steps',
        '--expect-no-changes',
        '--event-log',
        str(events),
    ]


@dataclass(frozen=True)
class Fields:
    """The preview planned no step that would change a resource: each field an `up` would rewrite, none when it writes nothing."""

    changes: tuple[Change, ...]


@dataclass(frozen=True)
class Stepped:
    """The preview planned a step that would change a resource.

    `uncounted` holds each such step the preview's exit does not count, and
    is empty where it exited `REFUSED`.
    """

    uncounted: tuple[States, ...] = ()


class Failed(RuntimeError):
    """The preview exited with neither 0 nor `REFUSED`, so it said nothing of what an `up` writes.

    `diagnostics` is what the run's document records: the error and warning
    messages, one per line, since a JSON preview that fails writes its error
    there and nothing on standard error. Where the document records none,
    `diagnostics` is empty and `unrecorded` says why.
    """

    def __init__(self, status: int, diagnostics: tuple[str, ...], unrecorded: str | None) -> None:
        super().__init__(f'the preview exited {status}')
        self.status: int = status
        self.diagnostics: tuple[str, ...] = diagnostics
        self.unrecorded: str | None = unrecorded


def _failed(status: int, printed: str) -> Failed:
    """The failure of a run that exited `status`, with the messages its document records or why it records none."""
    try:
        document = json.loads(printed)
    except ValueError:
        return Failed(status, (), 'the document is not JSON, so its diagnostics are unknown')
    diagnostics = cast('dict[str, object]', document).get('diagnostics') if isinstance(document, dict) else None
    if not isinstance(diagnostics, list):
        return Failed(status, (), 'the document records no diagnostics')
    return Failed(
        status,
        tuple(
            str(entry.get('message', '')).rstrip()
            for diagnostic in cast('list[object]', diagnostics)
            if isinstance(diagnostic, dict)
            and (entry := cast('dict[str, object]', diagnostic)).get('severity') != 'debug'
        ),
        None,
    )


def answer(status: int, printed: str, events: Path) -> Fields | Stepped:
    """What the JSON preview says, from its exit, its standard output and its event log at `events`.

    `Failed` for an exit other than 0 and `REFUSED`; `Unreadable` for a
    document or an event log that does not say what an `up` would write, a
    log the run never wrote among them.
    """
    if status == REFUSED:
        return Stepped()
    if status != 0:
        raise _failed(status, printed)
    try:
        log = events.read_text()
    except OSError as exc:
        raise Unreadable(f'the event log could not be read: {exc}') from exc
    steps = read_steps(printed)
    if uncounted := tuple(step for step in steps if step.op not in CHANGES_NO_RESOURCE):
        return Stepped(uncounted)
    return Fields(tuple(changes(steps, read_outputs(log))))
