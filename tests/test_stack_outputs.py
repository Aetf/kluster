"""What a StackReference hands back in place of a value, classified once for every reader of one.

The SDK's half first: the deserializer a reference's outputs go through drops
a null's key at every depth, which is why a reader looks for a missing key
rather than for a null. Then the classification each reader is built from,
which answers with a sentence for whatever is not a value of its shape and
never quotes the value, and the read, under mocks, in a preview and an update.
"""

from __future__ import annotations

import pytest
from pulumi.output import UNKNOWN
from referenced_stack import deserialized, read_through

from kluster.lib import stack_outputs

#: In a value's place, which no sentence may quote.
MARKER = 'marker'


def test_a_null_reads_back_as_no_key_at_every_depth() -> None:
    read_back = deserialized({'published': {'node-a': {'kept': 'x', 'null': None}}, 'null': None})

    assert read_back == {'published': {'node-a': {'kept': 'x'}}}


#: What can stand in where a non-empty mapping goes.
NOT_A_MAPPING: dict[str, object] = {
    'absent': None,
    'unknown': UNKNOWN,
    'elided-secret': {},
    'a-string': MARKER,
    'a-list': [MARKER],
}

#: What can stand in where a non-empty string goes.
NOT_A_STRING: dict[str, object] = {
    'absent': None,
    'unknown': UNKNOWN,
    'elided-secret': {},
    'a-mapping': {'a': MARKER},
    'empty': '',
    'a-number': 7,
}


@pytest.mark.parametrize('found', NOT_A_MAPPING)
def test_anything_but_a_non_empty_mapping_is_said_without_quoting_it(found: str) -> None:
    said = stack_outputs.not_a_mapping(NOT_A_MAPPING[found])

    assert said is not None
    assert MARKER not in said


@pytest.mark.parametrize('found', NOT_A_STRING)
def test_anything_but_a_non_empty_string_is_said_without_quoting_it(found: str) -> None:
    said = stack_outputs.not_a_string(NOT_A_STRING[found])

    assert said is not None
    assert MARKER not in said


def test_a_key_that_is_not_a_name_is_said() -> None:
    assert stack_outputs.not_a_name(1) is not None


def test_a_value_of_its_shape_is_found_to_be_nothing() -> None:
    assert stack_outputs.not_a_mapping({'a': None}) is None
    assert stack_outputs.not_a_string('x') is None
    assert stack_outputs.not_a_name('a') is None


async def classified(outputs: dict[str, object], *, preview: bool) -> str | None:
    """What `stack_outputs.read` hands its check for `the_output` of a stack publishing `outputs`, said."""
    return await read_through(
        lambda reference: stack_outputs.read(reference, 'the_output', stack_outputs.not_a_string),
        outputs,
        preview=preview,
    )


@pytest.mark.asyncio
async def test_a_preview_hands_the_check_an_unknown_rather_than_skipping_it() -> None:
    """A plain `apply` would not run on an unknown in a preview, and the preview would go on over nothing."""
    assert await classified({'the_output': UNKNOWN}, preview=True) == stack_outputs.not_a_string(UNKNOWN)


@pytest.mark.asyncio
async def test_an_update_hands_the_check_the_named_output_or_its_absence() -> None:
    assert await classified({'the_output': 'x'}, preview=False) is None

    assert await classified({'another_output': 'x'}, preview=False) == stack_outputs.not_a_string(None)


@pytest.mark.asyncio
async def test_a_preview_hands_the_check_the_absence_of_an_output_the_stack_does_not_publish() -> None:
    """An output the stack does not publish is absent in a preview too, never unknown."""
    assert await classified({'another_output': 'x'}, preview=True) == stack_outputs.not_a_string(None)
