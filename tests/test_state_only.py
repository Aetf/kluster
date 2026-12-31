"""`kluster.lib.state_only`'s reading of a preview: what an `up` would write that no step carries.

It is fed the exit, the document and the event log of a preview, in the
shapes `pulumi preview --json --show-sames` and its event log have at the
pinned release; `tests/test_stack_plan_engine.py` holds the reading to the
real ones.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from kluster.lib import state_only

STACK = 'physical'
URN = 'urn:pulumi:physical::kluster::pulumi-python:dynamic:Resource::first'
STACK_URN = 'urn:pulumi:physical::kluster::pulumi:pulumi:Stack::kluster-physical'

#: A resource's state as the JSON preview serializes it, with nothing that
#: differs between the two sides of a `same` step.
STATE: dict[str, object] = {
    'urn': URN,
    'custom': True,
    'type': 'pulumi-python:dynamic:Resource',
    'inputs': {'value': 'as it was', 'token': '[secret]'},
    'parent': STACK_URN,
    'provider': 'urn:pulumi:physical::kluster::pulumi:providers:pulumi-python::default::0d0c',
    'propertyDependencies': {'value': [], 'token': []},
    'created': '2026-11-17T10:03:00.787207002Z',
    'modified': '2026-11-17T10:03:00.787207002Z',
}


#: The key the pinned CLI's events mark a secret, an asset or an archive with.
SIG_KEY = '4dabf18193072939515e22adb298388d'


def secret(ciphertext: str = '[secret]') -> dict[str, str]:
    """A secret as the pinned CLI's event log carries it: the secret signature, and what it shows of the value."""
    return {SIG_KEY: '1b47061264138c4ac30d75fd1eb44270', 'ciphertext': ciphertext}


def outputs_event(urn: str, old: dict[str, object] | None, new: dict[str, object] | None) -> dict[str, object]:
    return {
        'resOutputsEvent': {
            'metadata': {
                'op': 'same',
                'urn': urn,
                'old': None if old is None else {'outputs': old},
                'new': None if new is None else {'outputs': new},
            }
        }
    }


#: The outputs event of the resource `STATE` is, the same on both sides.
RESOURCE_OUTPUTS = outputs_event(URN, {'value': 'as it was'}, {'value': 'as it was'})

SUMMARY: dict[str, object] = {'summaryEvent': {'resourceChanges': {'same': 2}}}


def _unchanged() -> list[dict[str, object]]:
    """The event log of a preview that finds the resource and the stack as they are."""
    return [RESOURCE_OUTPUTS, outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.1'}), SUMMARY]


@dataclass
class Recorded:
    """What a preview that plans no step it counts recorded: one resource's two states, and its event log."""

    old: dict[str, object] = field(default_factory=lambda: dict(STATE))
    new: dict[str, object] = field(default_factory=lambda: dict(STATE))
    #: The event log's lines, its summary included; `None` writes no log.
    events: list[dict[str, object]] | None = field(default_factory=_unchanged)
    #: The document as printed; `None` prints the step of `old` and `new`.
    document: str | None = None

    def fields(self, directory: Path) -> dict[tuple[str, str], state_only.Change]:
        """Each field the reading says an `up` would rewrite, by its resource and its path."""
        log = directory / 'events.jsonl'
        if self.events is not None:
            _ = log.write_text(''.join(json.dumps(event) + '\n' for event in self.events))
        step = {'op': 'same', 'urn': URN, 'oldState': self.old, 'newState': self.new}
        written = state_only.answer(0, self.document or json.dumps({'steps': [step]}), log)
        assert isinstance(written, state_only.Fields), written
        return {(change.urn, change.field): change for change in written.changes}


def test_a_same_step_whose_copied_and_relocated_fields_alone_differ_would_write_nothing(tmp_path: Path) -> None:
    """`id` and `outputs` are copied from the old state, and a registration's position moves with every edit."""
    old = STATE | {'id': 'stand-in', 'outputs': {'value': 'as it was'}, 'sourcePosition': 'project:///a.py#1'}
    new = STATE | {'sourcePosition': 'project:///a.py#9', 'stackTrace': [{'sourcePosition': 'project:///a.py#9'}]}

    assert Recorded(old=old, new=new).fields(tmp_path) == {}


DEFAULT_PROVIDER = 'urn:pulumi:physical::kluster::pulumi:providers:command::default_1_1_0'
EXPLICIT_PROVIDER = 'urn:pulumi:physical::kluster::pulumi:providers:command::command'


@pytest.mark.parametrize(
    ('urn', 'compared'),
    [
        pytest.param(DEFAULT_PROVIDER, False, id='a default provider'),
        pytest.param(EXPLICIT_PROVIDER, True, id='a provider the program declares'),
    ],
)
def test_the_outputs_of_a_provider_are_compared_only_where_the_program_declares_it(
    tmp_path: Path, urn: str, compared: bool
) -> None:
    """Pulumi mirrors `Pulumi.yaml` `config:` into default providers' outputs."""
    moved = outputs_event(urn, {'versions:other': '1.0'}, {'versions:other': '2.0'})

    fields = Recorded(events=[RESOURCE_OUTPUTS, moved, SUMMARY]).fields(tmp_path)

    assert set(fields) == ({(urn, 'outputs.versions:other')} if compared else set())


def test_a_step_the_previews_exit_does_not_count_is_a_step(tmp_path: Path) -> None:
    """A replaced resource's left-over old copy, which leaves the preview's exit 0."""
    document = json.dumps({'steps': [{'op': 'delete-replaced', 'urn': URN, 'oldState': STATE}]})
    log = tmp_path / 'events.jsonl'
    _ = log.write_text(json.dumps(SUMMARY) + '\n')

    written = state_only.answer(0, document, log)

    assert isinstance(written, state_only.Stepped)
    assert [step.urn for step in written.uncounted] == [URN]


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        pytest.param({}, {'protect': True}, id='an option set'),
        pytest.param({'protect': True}, {}, id='an option cleared'),
        pytest.param({}, {'aFieldOfALaterRelease': 'anything'}, id='a field no release names today'),
        pytest.param({'retainOnDelete': 1}, {'retainOnDelete': True}, id='a value equal only in Python'),
        pytest.param({'deletedWith': None}, {}, id='a null against an absent field'),
    ],
)
def test_a_state_field_the_program_moved_is_a_state_only_rewrite(
    tmp_path: Path, old: dict[str, object], new: dict[str, object]
) -> None:
    assert Recorded(old=STATE | old, new=STATE | new).fields(tmp_path) != {}


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        pytest.param({'dependencies': ['a', 'b', 'c']}, {'dependencies': ['c', 'a', 'b']}, id='dependencies'),
        pytest.param(
            {'propertyDependencies': {'value': ['a', 'b'], 'token': []}},
            {'propertyDependencies': {'value': ['b', 'a'], 'token': []}},
            id='the dependencies of an input',
        ),
        pytest.param(
            {'propertyDependencies': {'value': ['a'], 'token': []}},
            {'propertyDependencies': {'value': ['a']}},
            id='an input that depends on nothing, left out',
        ),
    ],
)
def test_the_same_dependencies_written_another_way_would_write_nothing(
    tmp_path: Path, old: dict[str, object], new: dict[str, object]
) -> None:
    """The engine lists a set's members in no fixed order, so a converged stack lists them afresh on every preview.

    Whether an input with no members is listed at all is the release's that
    wrote the state.
    """
    assert Recorded(old=STATE | old, new=STATE | new).fields(tmp_path) == {}


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        pytest.param({'dependencies': ['a', 'b']}, {'dependencies': ['b', 'c', 'a']}, id='a dependency added'),
        pytest.param({'dependencies': ['a', 'b', 'c']}, {'dependencies': ['c', 'a']}, id='a dependency removed'),
        pytest.param(
            {'propertyDependencies': {'value': ['a'], 'token': []}},
            {'propertyDependencies': {'value': ['b', 'a'], 'token': []}},
            id='a dependency of an input added',
        ),
        pytest.param(
            {'propertyDependencies': {'value': ['a', 'b'], 'token': []}},
            {'propertyDependencies': {'value': ['b'], 'token': []}},
            id='a dependency of an input removed',
        ),
    ],
)
def test_a_dependency_added_or_removed_is_a_state_only_rewrite(
    tmp_path: Path, old: dict[str, object], new: dict[str, object]
) -> None:
    assert Recorded(old=STATE | old, new=STATE | new).fields(tmp_path) != {}


def test_each_field_is_named_at_its_resource_with_both_of_its_values(tmp_path: Path) -> None:
    """A map field is opened a level, so its path names the key that moved."""
    fields = Recorded(
        new=STATE | {'protect': True, 'customTimeouts': {'create': 300}},
        events=[RESOURCE_OUTPUTS, outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.2'}), SUMMARY],
    ).fields(tmp_path)

    assert set(fields) == {(URN, 'protect'), (URN, 'customTimeouts.create'), (STACK_URN, 'outputs.address')}
    lines = state_only.section(STACK, list(fields.values())).splitlines()
    under_stack = lines[[line.strip() for line in lines].index(STACK_URN) + 1]
    assert 'outputs.address' in under_stack
    assert '10.0.5.1' in under_stack
    assert '10.0.5.2' in under_stack


@pytest.mark.parametrize(
    ('registered', 'last', 'moves'),
    [
        pytest.param({'address': 'as it was'}, {'address': 'moved'}, True, id='moved by its last event'),
        pytest.param({}, {'address': 'as it was'}, False, id='moved before its last event'),
    ],
)
def test_an_output_is_read_off_the_last_event_of_its_resource(
    tmp_path: Path, registered: dict[str, object], last: dict[str, object], moves: bool
) -> None:
    """The first event of a resource is its registration; the last holds the outputs the program registers."""
    was: dict[str, object] = {'address': 'as it was'}
    events = [RESOURCE_OUTPUTS, *(outputs_event(STACK_URN, was, new) for new in (registered, last)), SUMMARY]

    assert bool(Recorded(events=events).fields(tmp_path)) is moves


def test_a_secret_prints_as_the_clis_placeholder_whatever_its_event_carries(tmp_path: Path) -> None:
    carried = 'what-the-event-carried-beside-the-signature'
    events = [RESOURCE_OUTPUTS, outputs_event(STACK_URN, {'token': 'plain'}, {'token': secret(carried)}), SUMMARY]

    printed = state_only.section(STACK, list(Recorded(events=events).fields(tmp_path).values()))

    assert carried not in printed
    assert SIG_KEY not in printed
    assert any('outputs.token' in line and '[secret]' in line for line in printed.splitlines())


@pytest.mark.parametrize(
    'recorded',
    [
        pytest.param(Recorded(document='Previewing update (physical):'), id='a document that is not JSON'),
        pytest.param(Recorded(document=json.dumps({'changeSummary': {'same': 2}})), id='a document with no steps'),
        pytest.param(Recorded(events=None), id='no event log'),
        pytest.param(
            Recorded(document=json.dumps({'steps': [{'op': 'same', 'urn': URN}]})), id='a step with neither state'
        ),
        pytest.param(
            Recorded(events=[outputs_event(STACK_URN, {}, {}), SUMMARY]), id='a step whose outputs event the log lost'
        ),
        pytest.param(
            Recorded(
                events=[RESOURCE_OUTPUTS, outputs_event(STACK_URN, {'address': '10.0.5.1'}, {'address': '10.0.5.1'})]
            ),
            id='an event log cut short of its summary',
        ),
    ],
)
def test_a_record_that_does_not_say_what_an_up_writes_is_unreadable(tmp_path: Path, recorded: Recorded) -> None:
    with pytest.raises(state_only.Unreadable):
        _ = recorded.fields(tmp_path)
