"""Volume OCIDs read across a StackReference: each thing it can hand back in place of the map is refused by name.

What a StackReference reads back in place of an output's value
(`kluster.lib.stack_outputs`) -- a node without its boot volume among them,
for a boot volume the producer holds as null, since the SDK drops a null's
key -- and the ordinary mistakes of shape besides: a node or a volume keyed by
something other than a name, a node mapped straight to an OCID, and a volume
mapped to a string that is not one. A refusal is a `ValueError` whose message
names the output and the entries at fault, and never quotes what it found: the
string values below carry a marker the message must not contain.

The last cases read through the SDK: a null boot volume deserialized as a
StackReference's outputs are, and a StackReference under mocks in a preview
and an update, so the check is shown to run where a plain `apply` would skip
it.
"""

from __future__ import annotations

import pytest
from pulumi.output import UNKNOWN
from referenced_stack import deserialized, read_through

from kluster import conventions
from kluster.lib.stack_volumes import usable_volume_ids, volume_ids

#: In the refusals' place of the value, which the message must never quote.
MARKER = 'marker'

#: An OCID of each kind the map holds, as OCI spells them.
BOOT = 'ocid1.bootvolume.oc1.phx.boot-a'
BLOCK = 'ocid1.volume.oc1.phx.block-a'

#: What can stand in for the map, with the node and volume entries the refusal
#: blames.
NOT_A_MAP: dict[str, tuple[object, str | None, str | None]] = {
    'absent': (None, None, None),
    'unknown': (UNKNOWN, None, None),
    'elided-secret': ({}, None, None),
    'a-single-ocid': (BOOT, None, None),
    'node-key-not-a-string': ({1: {conventions.BOOT_VOLUME: BOOT}}, None, None),
    'node-unknown': ({'node-a': UNKNOWN}, 'node-a', None),
    'node-elided-secret': ({'node-a': {}}, 'node-a', None),
    'node-to-an-ocid': ({'node-a': f'ocid1.{MARKER}'}, 'node-a', None),
    'node-with-only-a-block-volume': ({'node-a': {'cache': BLOCK}}, 'node-a', None),
    'second-node-without-its-boot-volume': (
        {'node-a': {conventions.BOOT_VOLUME: BOOT}, 'node-b': {'cache': BLOCK}},
        'node-b',
        None,
    ),
    'volume-key-not-a-string': ({'node-a': {2: BOOT}}, 'node-a', None),
    'volume-unknown': ({'node-a': {conventions.BOOT_VOLUME: UNKNOWN}}, 'node-a', conventions.BOOT_VOLUME),
    'volume-elided-secret': ({'node-a': {conventions.BOOT_VOLUME: {}}}, 'node-a', conventions.BOOT_VOLUME),
    'volume-empty': ({'node-a': {conventions.BOOT_VOLUME: ''}}, 'node-a', conventions.BOOT_VOLUME),
    'volume-display-name': ({'node-a': {conventions.BOOT_VOLUME: f'{MARKER}-boot'}}, 'node-a', conventions.BOOT_VOLUME),
    'volume-not-a-string': ({'node-a': {conventions.BOOT_VOLUME: 7}}, 'node-a', conventions.BOOT_VOLUME),
    # The fault is found wherever it is, not only in the first entry.
    'second-node-at-fault': (
        {
            'node-a': {conventions.BOOT_VOLUME: BOOT},
            'node-b': {conventions.BOOT_VOLUME: BOOT, 'cache': f'{MARKER}-cache'},
        },
        'node-b',
        'cache',
    ),
}


@pytest.mark.parametrize('found', NOT_A_MAP)
def test_anything_but_a_map_of_volume_ocids_is_refused_naming_the_output_and_what_it_is(found: str) -> None:
    value, node, volume = NOT_A_MAP[found]

    with pytest.raises(ValueError) as refused:
        _ = usable_volume_ids('the_output', value)

    # The message names the output and every entry at fault, and never quotes a
    # value.
    message = str(refused.value)
    assert "'the_output'" in message
    assert all(repr(entry) in message for entry in (node, volume) if entry is not None)
    assert MARKER not in message


def test_a_map_of_volume_ocids_is_handed_on_as_it_is() -> None:
    ids = {
        'node-a': {conventions.BOOT_VOLUME: BOOT, 'cache': BLOCK},
        'node-b': {conventions.BOOT_VOLUME: 'ocid1.bootvolume.oc1.phx.boot-b'},
    }

    assert usable_volume_ids('the_output', ids) == ids


def test_a_null_boot_volume_reads_back_as_a_node_without_it_and_is_refused() -> None:
    """What a StackReference hands over for a producer whose state holds a node's boot volume as null.

    The SDK drops the null's key on the way (`kluster.lib.stack_outputs`), so
    the node arrives holding only its block volume, and the reader looks for
    the missing key rather than for a null.
    """
    read_back = deserialized({'the_output': {'node-a': {conventions.BOOT_VOLUME: None, 'cache': BLOCK}}})['the_output']

    with pytest.raises(ValueError) as refused:
        _ = usable_volume_ids('the_output', read_back)

    assert str(refused.value) == refusal({'node-a': {'cache': BLOCK}})


def refusal(value: object) -> str:
    """What the module's check says of `value` read as the output `the_output`, with no StackReference between."""
    with pytest.raises(ValueError) as refused:
        _ = usable_volume_ids('the_output', value)
    return str(refused.value)


async def read(value: object, *, preview: bool) -> object:
    """`value`, read back as the output `the_output` of a referenced stack through the module."""
    return await read_through(
        lambda reference: volume_ids(reference, 'the_output'), {'the_output': value}, preview=preview
    )


@pytest.mark.asyncio
async def test_a_preview_refuses_an_unknown_rather_than_skipping_the_check() -> None:
    """A plain `apply` would not run on an unknown in a preview, and the preview would go on over nothing."""
    with pytest.raises(ValueError) as refused:
        _ = await read(UNKNOWN, preview=True)

    assert str(refused.value) == refusal(UNKNOWN)


@pytest.mark.asyncio
async def test_an_update_refuses_an_absent_output() -> None:
    with pytest.raises(ValueError) as refused:
        _ = await read(None, preview=False)

    assert str(refused.value) == refusal(None)


@pytest.mark.asyncio
async def test_a_published_map_reads_through_unchanged() -> None:
    ids = {'node-a': {conventions.BOOT_VOLUME: BOOT, 'cache': BLOCK}}

    assert await read(ids, preview=False) == ids
