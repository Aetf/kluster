"""Volume OCIDs read out of another stack's outputs, refused unless they are a node-to-volume-to-OCID map.

A stack that publishes its volumes' OCIDs keys them by node and then by the
volume's name, every node's boot volume under `conventions.outputs.BOOT_VOLUME`,
and a consumer reads the map through a `StackReference` (framework/pulumi.md
§3.1). What the reference reads back in place of a value
(`kluster.lib.stack_outputs`, which says what each is and why) becomes, carried
on unchecked, a map with no volume in it, a node without its boot volume --
the SDK drops the key of an entry the producer holds as null -- or a volume
whose id is `"None"`, and whatever reads the map by a volume's OCID quietly
finds nothing.

So a program that hands the map to a resource reads it through here, and
anything but a non-empty map of maps of OCIDs, each holding its node's boot
volume, stops the run at the read, naming the output and what it held, and
never the value itself. A missing key is caught only where the reader knows to
expect it, so the boot volume is the one volume every node is held to. The
check runs unknowns included, so a preview refuses what an update would.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

import pulumi

from kluster import conventions
from kluster.lib import stack_outputs

__all__ = (
    'OCID_PREFIX',
    'usable_volume_ids',
    'volume_ids',
)

#: What every OCID starts with: the version of its format, which is the only one
#: OCI issues (`ocid1.<resource type>.<realm>.[region].<unique id>`).
OCID_PREFIX = 'ocid1.'


def volume_ids(reference: pulumi.StackReference, output: str) -> pulumi.Output[dict[str, dict[str, str]]]:
    """The output `output` of the referenced stack, refused unless it maps nodes to volume names to OCIDs."""
    return stack_outputs.read(reference, output, lambda value: usable_volume_ids(output, value))


def usable_volume_ids(output: str, value: object) -> dict[str, dict[str, str]]:
    """`value` if it maps nodes to volume names to OCIDs, else a refusal saying what it is -- never a value in it.

    The refusal is a `ValueError` whose message names the output, the node and
    volume entries at fault, and what they held.
    """
    said = _not_volume_ids(value)
    if said is not None:
        raise ValueError(
            f'the {output!r} output is {said}; a node-to-volume-to-OCID mapping is read from it, and nothing is '
            'declared with what it holds'
        )
    nodes = cast('Mapping[str, Mapping[str, str]]', value)
    return {node: dict(volumes) for node, volumes in nodes.items()}


def _not_volume_ids(value: object) -> str | None:
    """What `value` is, if it is not a node-to-volume-to-OCID map holding every node's boot volume; else `None`."""
    said = stack_outputs.not_a_mapping(value)
    if said is not None:
        return said
    for node, volumes in cast('Mapping[object, object]', value).items():
        said = stack_outputs.not_a_name(node)
        if said is not None:
            return f'a mapping with {said}'
        said = stack_outputs.not_a_mapping(volumes)
        if said is not None:
            return f'a mapping whose {node!r} entry is {said}'
        for volume, ocid in cast('Mapping[object, object]', volumes).items():
            said = stack_outputs.not_a_name(volume)
            if said is not None:
                return f'a mapping whose {node!r} entry has {said}'
            said = _not_an_ocid(ocid)
            if said is not None:
                return f'a mapping whose {node!r} entry maps {volume!r} to {said}'
        if conventions.BOOT_VOLUME not in cast('Mapping[object, object]', volumes):
            return (
                f'a mapping whose {node!r} entry holds no {conventions.BOOT_VOLUME!r} volume, which is how a StackReference '
                'reads back a null: the producing stack holds no OCID for that boot volume'
            )
    return None


def _not_an_ocid(value: object) -> str | None:
    """What `value` is, if it is not an OCID; `None` if it is one."""
    said = stack_outputs.not_a_string(value)
    if said is not None:
        return said
    return None if cast('str', value).startswith(OCID_PREFIX) else 'a string that is not an OCID'
