"""VNIC OCIDs read across a StackReference: each thing it can hand back in place of the map is refused by name.

What a StackReference reads back in place of an output's value
(`kluster.lib.stack_outputs`), and the ordinary mistakes of shape besides: a
node keyed by something other than a name, a node mapped to a mapping, and a
node mapped to a string that is not an OCID. A refusal is a `ValueError` whose
message names the output and the entry at fault, and never quotes what it
found: the string values below carry a marker the message must not contain.

A node the map lacks is not this reader's to catch: which nodes to expect is
the pull's knowledge, and its targets refuse a missing one by name.
"""

from __future__ import annotations

import pytest
from pulumi.output import UNKNOWN
from referenced_stack import read_through

from kluster.lib.stack_vnics import usable_vnic_ids, vnic_ids

#: In the refusals' place of the value, which the message must never quote.
MARKER = 'marker'

#: A VNIC's OCID, as OCI spells it.
VNIC = 'ocid1.vnic.oc1.phx.vnic-a'

#: What can stand in for the map, with the node entry the refusal blames.
NOT_A_MAP: dict[str, tuple[object, str | None]] = {
    'absent': (None, None),
    'unknown': (UNKNOWN, None),
    'elided-secret': ({}, None),
    'a-single-ocid': (VNIC, None),
    'node-key-not-a-string': ({1: VNIC}, None),
    'node-unknown': ({'node-a': UNKNOWN}, 'node-a'),
    'node-elided-secret': ({'node-a': {}}, 'node-a'),
    'node-to-a-mapping': ({'node-a': {'primary': VNIC}}, 'node-a'),
    'node-empty': ({'node-a': ''}, 'node-a'),
    'node-display-name': ({'node-a': f'{MARKER}-vnic'}, 'node-a'),
    # The fault is found wherever it is, not only in the first entry.
    'second-node-at-fault': ({'node-a': VNIC, 'node-b': f'{MARKER}-vnic'}, 'node-b'),
}


@pytest.mark.parametrize('found', NOT_A_MAP)
def test_anything_but_a_map_of_vnic_ocids_is_refused_naming_the_output_and_what_it_is(found: str) -> None:
    value, node = NOT_A_MAP[found]

    with pytest.raises(ValueError) as refused:
        _ = usable_vnic_ids('the_output', value)

    message = str(refused.value)
    assert "'the_output'" in message
    assert node is None or repr(node) in message
    assert MARKER not in message


@pytest.mark.asyncio
async def test_a_published_map_reads_through_unchanged() -> None:
    ids = {'node-a': VNIC, 'node-b': 'ocid1.vnic.oc1.phx.vnic-b'}

    read = await read_through(lambda reference: vnic_ids(reference, 'the_output'), {'the_output': ids}, preview=False)

    assert read == ids


@pytest.mark.asyncio
async def test_a_preview_refuses_an_unknown_rather_than_skipping_the_check() -> None:
    """The reader's check runs through `stack_outputs.read`, which runs it on an unknown in a preview."""
    with pytest.raises(ValueError, match="'the_output'"):
        _ = await read_through(
            lambda reference: vnic_ids(reference, 'the_output'), {'the_output': UNKNOWN}, preview=True
        )
