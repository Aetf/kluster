"""The lists of a resource's state that hold sets, and a state read by their members.

The engine writes those lists in a fresh order on every registration
(`DEPENDENCIES`), so a comparison of two states that looks for a change of
members, and not of order, reads each one through `by_members`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import cast

#: The field of a resource's state that lists a set, and the field that maps
#: each input to one. The engine gathers their members in a set and lists them
#: in its map's iteration order (`pkg/resource/deploy/source_eval.go`), so two
#: registrations of the same members list them in different orders, and no
#: `up` settles one. They compare by their members; every other list in a
#: state, those inside `inputs` among them, is a value whose order counts.
#: An input that depends on nothing is an empty list in a state 3.274.1 wrote
#: and absent from one 3.281.0 wrote (`extractPropertyDependencies` in
#: `pkg/resource/deploy/step_generator.go`), and the engine reads both alike,
#: so neither is a member to compare.
DEPENDENCIES = 'dependencies'
PROPERTY_DEPENDENCIES = 'propertyDependencies'


def by_members(state: Mapping[str, object]) -> Mapping[str, object]:
    """`state` with its dependency lists comparable by their members.

    `DEPENDENCIES` and each list of `PROPERTY_DEPENDENCIES` come in one order,
    each member once, and no input that depends on nothing.
    """
    ordered = dict(state)
    if isinstance(listed := ordered.get(DEPENDENCIES), list):
        ordered[DEPENDENCIES] = _members(cast('list[object]', listed))
    if isinstance(mapped := ordered.get(PROPERTY_DEPENDENCIES), dict):
        held = {
            key: _members(cast('list[object]', value)) if isinstance(value, list) else value
            for key, value in cast('dict[str, object]', mapped).items()
            if value != []
        }
        if held:
            ordered[PROPERTY_DEPENDENCIES] = held
        else:
            del ordered[PROPERTY_DEPENDENCIES]
    return ordered


def _members(listed: list[object]) -> list[object]:
    """The members of `listed`, each once, in the order of their JSON."""
    by_json = {json.dumps(member, sort_keys=True): member for member in listed}
    return [by_json[key] for key in sorted(by_json)]
