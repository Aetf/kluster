"""What a saved update plan lets an `up` change.

`pulumi up --plan <file>` holds every create, update, replacement and delete
to the file, and the file lists each of those its preview planned, whether or
not the preview's exit counts it. So what such an `up` may change at a
provider is read from the file, and not from the exit of the preview that
wrote it.

**What it does not hold is a read, a refresh and an import**, each of which
asks a provider for a reading and for no change. An import may still change
the state: one that the plan did not have is adopted before the `up` is
refused, and the next plan exits 0. The file lists no import, so none is
refused here. The preview's exit is 7 for one it meets, and framework/ci.md §3
says why none of the program's can appear after it.

**This module is a workaround** (style/README.md, "A workaround for an
upstream defect is a layer of its own"). *The fault*: the exit of `pulumi
preview --expect-no-changes` leaves out a step that changes a resource, the
delete of a replaced resource's left-over old copy
(`pulumi_engine.OLD_COPY_DELETE`). An `up` nobody read the plan of would make
it. *The layer* is this module and what `cli.plan` does where it finds an
operation. *It goes* once that exit is 7 for such a delete. *The tripwire* is
`tests/test_stack_plan_engine.py`'s
`test_a_replaced_resources_left_over_old_copy_is_a_step_the_previews_own_exit_does_not_count`,
red on the release whose exit counts it.

**A plan is refused for any operation outside `CHANGES_NO_RESOURCE`, on
anything but a default provider.** An operation a later release adds is
refused until it is known. A default provider is no resource a
provider holds: the engine makes one entry of it per version of a package,
so a release of the package creates one and deletes the other, on a plan
that leaves every resource as it is.
"""

from __future__ import annotations

import json
from typing import cast

from kluster.lib import Refused, pulumi_engine
from kluster.lib.state_only import CHANGES_NO_RESOURCE, default_provider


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
        if default_provider(urn):
            continue
        found += [
            f'{operation} {urn}' + (' (a left-over old copy)' if operation == pulumi_engine.OLD_COPY_DELETE else '')
            for operation in cast('list[object]', operations)
            if operation not in CHANGES_NO_RESOURCE
        ]
    return found
