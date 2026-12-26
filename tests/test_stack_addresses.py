"""Addresses and networks read across a StackReference: each thing it can hand back in place of one is refused by name.

What a StackReference reads back in place of an output's value
(`kluster.lib.stack_outputs`), and the ordinary mistakes besides, a string
that is not an address and an address of the other family, for each shape of
output the module reads. A mapping is refused as `UnusableAddressOutput`, and
an address and a network, whose reads only a declaration makes, as a
`ValueError`. The
message names the output, the family read from it and the entry at fault, and
never quotes what it found: the string values below carry a marker the message
must not contain.

The last cases read through a StackReference under mocks, a preview and an
update, so the check is shown to run where a plain `apply` would skip it.
"""

from __future__ import annotations

import pytest
from pulumi.output import UNKNOWN
from referenced_stack import read_through

from kluster.lib.stack_addresses import (
    Family,
    UnusableAddressOutput,
    address,
    addresses_by_name,
    network,
    usable_address,
    usable_addresses,
)

#: What each shape of output is refused as, by whether it is the mapping.
REFUSAL: dict[bool, type[Exception]] = {False: ValueError, True: UnusableAddressOutput}

#: In the refusals' place of the value, which the message must never quote.
MARKER = 'marker'

#: What can stand in for one address.
NOT_AN_ADDRESS: dict[str, object] = {
    'absent': None,
    'unknown': UNKNOWN,
    'elided-secret': {},
    'empty': '',
    'hostname': f'{MARKER}.example',
    'not-a-string': [],
}

#: What can stand in for a name-to-address mapping, with the entry the refusal
#: blames.
NOT_A_MAPPING: dict[str, tuple[object, str | None]] = {
    'absent': (None, None),
    'unknown': (UNKNOWN, None),
    'elided-secret': ({}, None),
    'a-single-address': ('192.0.2.1', None),
    'entry-unknown': ({'node-a': UNKNOWN}, 'node-a'),
    'entry-not-an-address': ({'node-a': f'{MARKER}.example'}, 'node-a'),
    'entry-wrong-family': ({'node-a': '2001:db8::1'}, 'node-a'),
    'key-not-a-string': ({1: '192.0.2.1'}, None),
    # The fault is found wherever it is, not only in the first entry.
    'second-entry-at-fault': ({'node-a': '192.0.2.1', 'node-b': ''}, 'node-b'),
}

#: What can stand in for one IPv6 network.
NOT_A_NETWORK: dict[str, object] = {
    'absent': None,
    'unknown': UNKNOWN,
    'elided-secret': {},
    'empty': '',
    'an-address': '2001:db8::1',
    'wrong-family': '192.0.2.0/24',
    'not-a-network': f'{MARKER}/60',
    # A network has no bit set past its length: this is a host and its length.
    'a-host-in-its-network': '2001:db8::1/60',
}


@pytest.mark.parametrize('found', NOT_AN_ADDRESS)
def test_anything_but_an_address_is_refused_naming_the_output_and_what_it_is(found: str) -> None:
    with pytest.raises(ValueError) as refused:
        _ = usable_address('the_output', 4, NOT_AN_ADDRESS[found])

    # The message names the output and never quotes a value.
    assert "'the_output'" in str(refused.value)
    assert MARKER not in str(refused.value)


@pytest.mark.parametrize(('family', 'other'), [(4, '2001:db8::1'), (6, '192.0.2.1')])
def test_an_address_of_the_other_family_is_refused(family: Family, other: str) -> None:
    with pytest.raises(ValueError) as refused:
        _ = usable_address('the_output', family, other)

    assert other not in str(refused.value)


@pytest.mark.parametrize(('family', 'value'), [(4, '192.0.2.1'), (6, '2001:db8::1')])
def test_an_address_of_its_family_is_handed_on_as_it_is(family: Family, value: str) -> None:
    assert usable_address('the_output', family, value) == value


@pytest.mark.parametrize('found', NOT_A_MAPPING)
def test_anything_but_a_mapping_of_addresses_is_refused_naming_the_output_and_what_it_is(found: str) -> None:
    value, entry = NOT_A_MAPPING[found]

    with pytest.raises(UnusableAddressOutput) as refused:
        _ = usable_addresses('the_output', 4, value)

    # The message names the output and the entry at fault, and never quotes a value.
    message = str(refused.value)
    assert "'the_output'" in message
    assert entry is None or repr(entry) in message
    assert MARKER not in message


@pytest.mark.parametrize('family', [4, 6])
@pytest.mark.parametrize('mapping', [False, True], ids=['address', 'mapping'])
def test_a_refusal_names_the_family_it_was_read_for(mapping: bool, family: Family) -> None:
    with pytest.raises(REFUSAL[mapping]) as refused:
        _ = usable_addresses('the_output', family, None) if mapping else usable_address('the_output', family, None)

    assert f'IPv{family}' in str(refused.value)


def test_a_mapping_of_addresses_of_its_family_is_handed_on_as_it_is() -> None:
    nodes = {'node-a': '2001:db8::1', 'node-b': '2001:db8::2'}

    assert usable_addresses('the_output', 6, nodes) == nodes


def refusal(value: object, *, mapping: bool) -> str:
    """What the module's check says of `value` read as the output `the_output`, with no StackReference between."""
    with pytest.raises(REFUSAL[mapping]) as refused:
        _ = usable_addresses('the_output', 4, value) if mapping else usable_address('the_output', 4, value)
    return str(refused.value)


async def read(value: object, *, preview: bool, mapping: bool) -> object:
    """`value`, read back as the output `the_output` of a referenced stack through the module."""
    return await read_through(
        lambda reference: (
            addresses_by_name(reference, 'the_output', 4) if mapping else address(reference, 'the_output', 4)
        ),
        {'the_output': value},
        preview=preview,
    )


@pytest.mark.parametrize('mapping', [False, True], ids=['address', 'mapping'])
@pytest.mark.asyncio
async def test_a_preview_refuses_an_unknown_rather_than_skipping_the_check(mapping: bool) -> None:
    """A plain `apply` would not run on an unknown in a preview, and the preview would go on over nothing."""
    with pytest.raises(REFUSAL[mapping]) as refused:
        _ = await read(UNKNOWN, preview=True, mapping=mapping)

    assert str(refused.value) == refusal(UNKNOWN, mapping=mapping)


@pytest.mark.parametrize('mapping', [False, True], ids=['address', 'mapping'])
@pytest.mark.asyncio
async def test_an_update_refuses_an_absent_output(mapping: bool) -> None:
    with pytest.raises(REFUSAL[mapping]) as refused:
        _ = await read(None, preview=False, mapping=mapping)

    assert str(refused.value) == refusal(None, mapping=mapping)


@pytest.mark.asyncio
async def test_a_published_mapping_reads_through_unchanged() -> None:
    nodes = {'node-a': '192.0.2.1'}

    assert await read(nodes, preview=False, mapping=True) == nodes


@pytest.mark.parametrize('found', NOT_A_NETWORK)
@pytest.mark.asyncio
async def test_anything_but_a_network_is_refused_at_the_read_naming_the_output(found: str) -> None:
    """Read in an update, but for the unknown, which only a preview reads back and a plain `apply` would skip."""
    value = NOT_A_NETWORK[found]

    with pytest.raises(ValueError) as refused:
        _ = await read_through(
            lambda reference: network(reference, 'the_output', 6), {'the_output': value}, preview=value is UNKNOWN
        )

    message = str(refused.value)
    assert "'the_output'" in message
    assert not (isinstance(value, str) and value and value in message)


@pytest.mark.asyncio
async def test_a_network_of_its_family_reads_through_with_its_length() -> None:
    read_back = await read_through(
        lambda reference: network(reference, 'the_output', 6), {'the_output': '2001:db8:70::/60'}, preview=False
    )

    assert read_back == '2001:db8:70::/60'
