"""What a saved update plan lets an `up` change: the guard of an `up` that nobody reviews.

`pulumi up --plan <file>` holds every step of a resource the program
registers, and every delete, to the file, and the file lists each of those
its preview planned, whether or not the preview's exit counts it
(`kluster.lib.state_only`). What it does not hold, a read, a refresh and an
import, asks a provider for a reading and for no change. So what such an `up`
may change is read from the file, and not from the exit of the preview that
wrote it.

**A plan is refused for any operation outside `CHANGES_NO_RESOURCE`, on
anything but a default provider.** The verdict of `stack-plan` goes by the
same operations, so a plan refused here is a resource step to the next
verdict, and waits for a reviewer then. A default provider is no resource a
provider holds: the engine makes one entry of it per version of a package,
so a release of the package creates one and deletes the other, on a plan
that leaves every resource as it is.
"""

from __future__ import annotations

import json
from typing import cast

from kluster.lib import Refused
from kluster.lib.state_only import CHANGES_NO_RESOURCE


def refused(plan: str) -> list[str]:
    """Each operation of `plan`, a saved update plan, that would change a resource, as `<operation> <URN>`.

    An old copy shares its URN with the live resource, so its delete says that it is the old copy's.
    Refuses a plan that does not say which operations it allows.
    """
    try:
        document = json.loads(plan)
    except ValueError as exc:
        raise Refused(f'the saved plan is not JSON: {exc}') from exc
    # `DeploymentPlanV1`, sdk/go/common/apitype/plan.go at 3.281.0. Every plan
    # names the stack's own resource, so one that names none was misread.
    planned = cast('dict[str, object]', document).get('resourcePlans') if isinstance(document, dict) else None
    if not isinstance(planned, dict) or not planned:
        raise Refused('the saved plan names no resource')
    found: list[str] = []
    for urn, resource in cast('dict[str, object]', planned).items():
        operations = cast('dict[str, object]', resource).get('steps') if isinstance(resource, dict) else None
        if not isinstance(operations, list) or not operations:
            raise Refused(f'the saved plan does not say what it allows {urn}')
        if _default_provider(urn):
            continue
        found += [
            f'{operation} {urn}' + (' (a left-over old copy)' if operation == 'delete-replaced' else '')
            for operation in cast('list[object]', operations)
            if operation not in CHANGES_NO_RESOURCE
        ]
    return found


def _default_provider(urn: str) -> bool:
    """The engine's own reading, by type and name (`IsDefaultProvider`, sdk/go/common/providers/reference.go)."""
    *_, types, name = urn.split('::', 3)
    return types.startswith('pulumi:providers:') and name.startswith('default')
