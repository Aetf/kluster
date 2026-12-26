"""Addresses and networks read out of another stack's outputs, refused unless they are what the reader asked for.

A program that hands an address output to a resource reads it through here,
and anything a `StackReference` hands back in place of an address
(`kluster.lib.stack_outputs`, which says what each is and why), or anything
but an address of the family it needs, stops the run at the read, naming the
output and what it held and never the value itself. The check runs unknowns
included, so a preview refuses what an update would.

These shapes of output are read:

-   one address (`address`);
-   a mapping from a name the producer chose -- a node's -- to one address
    each (`addresses_by_name`). An empty mapping is refused too, since an
    elided secret reads back as one and no reader of a set of node addresses
    wants none;
-   one network with its prefix length (`network`). An address is refused,
    since it says nothing of the length.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from typing import Literal, cast

import pulumi

from kluster.lib import Refused, stack_outputs

__all__ = (
    'Family',
    'UnusableAddressOutput',
    'address',
    'addresses_by_name',
    'network',
    'usable_address',
    'usable_addresses',
)

#: An IP version, as `ipaddress` numbers them.
type Family = Literal[4, 6]


class UnusableAddressOutput(Refused):
    """A stack output read for a mapping of names to addresses holds something that is not one.

    Its message names the output, the family read from it, the entry at
    fault, and what it held, and never quotes the value.
    """


def address(reference: pulumi.StackReference, output: str, family: Family) -> pulumi.Output[str]:
    """The output `output` of the referenced stack, refused unless it is an IPv`family` address."""
    return stack_outputs.read(reference, output, lambda value: usable_address(output, family, value))


def addresses_by_name(reference: pulumi.StackReference, output: str, family: Family) -> pulumi.Output[dict[str, str]]:
    """The output `output` of the referenced stack, refused unless it maps names to IPv`family` addresses."""
    return stack_outputs.read(reference, output, lambda value: usable_addresses(output, family, value))


def network(reference: pulumi.StackReference, output: str, family: Family) -> pulumi.Output[str]:
    """The output `output` of the referenced stack, refused unless it is an IPv`family` network with its prefix length."""
    return stack_outputs.read(reference, output, lambda value: _usable_network(output, family, value))


def usable_address(output: str, family: Family, value: object) -> str:
    """`value` if it is an IPv`family` address, else a `ValueError` saying what it is -- never the value itself.

    A `ValueError` and not `usable_addresses`' `UnusableAddressOutput`, since
    only a declaration calls this (style/python.md, "The receiver of a refusal
    decides its type").
    """
    said = _not_an_address(family, value)
    if said is None:
        return cast('str', value)
    raise ValueError(
        f'the {output!r} output is {said}; an IPv{family} address is read from it, and nothing is declared with '
        'what it holds'
    )


def usable_addresses(output: str, family: Family, value: object) -> dict[str, str]:
    """`value` if it maps names to IPv`family` addresses, else an `UnusableAddressOutput` saying what it is -- never a value in it."""
    said = _not_addresses(family, value)
    if said is None:
        return dict(cast('Mapping[str, str]', value))
    raise UnusableAddressOutput(
        f'the {output!r} output is {said}; a name-to-IPv{family}-address mapping is read from it, and nothing is '
        'declared with what it holds'
    )


def _usable_network(output: str, family: Family, value: object) -> str:
    """`value` if it is an IPv`family` network with its prefix length, else a `ValueError` saying what it is -- never the value itself."""
    said = _not_a_network(family, value)
    if said is None:
        return cast('str', value)
    raise ValueError(
        f'the {output!r} output is {said}; an IPv{family} network is read from it, and nothing is declared with '
        'what it holds'
    )


def _not_addresses(family: Family, value: object) -> str | None:
    """What `value` is, if it does not map names to IPv`family` addresses; `None` if it does."""
    said = stack_outputs.not_a_mapping(value)
    if said is not None:
        return said
    for name, entry in cast('Mapping[object, object]', value).items():
        said = stack_outputs.not_a_name(name)
        if said is not None:
            return f'a mapping with {said}'
        said = _not_an_address(family, entry)
        if said is not None:
            return f'a mapping whose {name!r} entry is {said}'
    return None


def _not_an_address(family: Family, value: object) -> str | None:
    """What `value` is, if it is not an IPv`family` address; `None` if it is one."""
    said = stack_outputs.not_a_string(value)
    if said is not None:
        return said
    try:
        parsed = ipaddress.ip_address(cast('str', value))
    except ValueError:
        return 'a string that is not an address'
    return None if parsed.version == family else f'an IPv{parsed.version} address'


def _not_a_network(family: Family, value: object) -> str | None:
    """What `value` is, if it is not an IPv`family` network with its prefix length; `None` if it is one."""
    said = stack_outputs.not_a_string(value)
    if said is not None:
        return said
    text = cast('str', value)
    # `ipaddress` reads a bare address as a network of that one address.
    if '/' not in text:
        return 'a string with no prefix length'
    try:
        parsed = ipaddress.ip_network(text)
    except ValueError:
        return 'a string that is not a network'
    return None if parsed.version == family else f'an IPv{parsed.version} network'
