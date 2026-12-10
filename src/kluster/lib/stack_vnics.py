"""VNIC OCIDs read out of another stack's outputs, refused unless they are a node-to-OCID map.

A stack that publishes its nodes' VNICs keys each node's primary VNIC OCID by
the node's name, and a consumer reads the map through a `StackReference`
(framework/pulumi.md §3.1). What the reference reads back in place of a value
(`kluster.lib.stack_outputs`, which says what each is and why) becomes,
carried on unchecked, a map with no node in it, a node without its entry --
the SDK drops the key of an entry the producer holds as null -- or a VNIC
whose id is `"None"`, and whatever reads the map by a VNIC's OCID quietly
finds nothing.

So a program that hands the map to a resource reads it through here, and
anything but a non-empty map of names to OCIDs stops the run at the read,
naming the output and what it held, and never the value itself. A node the
map lacks is caught where the reader knows which nodes to expect. The check
runs unknowns included, so a preview refuses what an update would.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

import pulumi

from kluster.lib import stack_outputs

__all__ = (
    'usable_vnic_ids',
    'vnic_ids',
)


def vnic_ids(reference: pulumi.StackReference, output: str) -> pulumi.Output[dict[str, str]]:
    """The output `output` of the referenced stack, refused unless it maps nodes to VNIC OCIDs."""
    return stack_outputs.read(reference, output, lambda value: usable_vnic_ids(output, value))


def usable_vnic_ids(output: str, value: object) -> dict[str, str]:
    """`value` if it maps nodes to OCIDs, else a refusal saying what it is -- never a value in it.

    The refusal is a `ValueError` whose message names the output, the node
    entry at fault, and what it held.
    """
    said = _not_vnic_ids(value)
    if said is not None:
        raise ValueError(
            f'the {output!r} output is {said}; a node-to-VNIC-OCID mapping is read from it, and nothing is declared '
            'with what it holds'
        )
    return dict(cast('Mapping[str, str]', value))


def _not_vnic_ids(value: object) -> str | None:
    """What `value` is, if it is not a node-to-OCID map; else `None`."""
    said = stack_outputs.not_a_mapping(value)
    if said is not None:
        return said
    for node, ocid in cast('Mapping[object, object]', value).items():
        said = stack_outputs.not_a_name(node)
        if said is not None:
            return f'a mapping with {said}'
        said = stack_outputs.not_an_ocid(ocid)
        if said is not None:
            return f'a mapping whose {node!r} entry is {said}'
    return None
