"""What a run carries for a replacement of the appliance's box: the permission, and the bundle its dump connects with (rfc-006 §4.3).

Values that belong to one invocation rather than to the stack: the
`operator-stack` driver sets them on the process it starts for `up --force` and
`up --replace`, and the hooks on the instance read them where they act on them
(framework/pulumi.md §3). Never stack configuration, which is committed and
would hand them to every later run. Here because the driver, a script, and the
component that registers the hooks both name them, and neither imports the
other (style/pulumi.md, "Layering").
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from kluster.lib.state_backend import state, table

#: The variable, and the one value that grants the permission.
ENV = 'KLUSTER_STATE_BACKEND_REPLACE'
GRANTED = '1'

#: What a refusal tells the operator to run instead, under the ledger issue
#: the run is made under (framework/pulumi.md §3.3).
REMEDY = 'operator-stack state-backend up --force --issue N'

#: The variable naming the client bundle the dump of the outgoing box connects
#: with, an absolute directory, where that is not the workstation's slot: the
#: box being replaced admits the leaves of the CA it was rendered under, and a
#: regenerated CA's bundle in the slot no longer opens it (physical/state-backend.md
#: §1).
DUMP_BUNDLE_ENV = 'KLUSTER_STATE_BACKEND_DUMP_BUNDLE'


def granted(environ: Mapping[str, str] | None = None) -> bool:
    """Whether this process carries the permission: `ENV` is `GRANTED`, and nothing else is."""
    return (os.environ if environ is None else environ).get(ENV) == GRANTED


def dump_bundle(environ: Mapping[str, str] | None = None) -> Path | None:
    """The bundle directory `DUMP_BUNDLE_ENV` names; None where it is unset or empty."""
    named = (os.environ if environ is None else environ).get(DUMP_BUNDLE_ENV)
    return Path(named) if named else None


def refuse_another_backend(slot: Path, named: Path) -> None:
    """Refuse a dump bundle that does not reach the backend the slot's bundle does.

    A bundle carries its own connection string, so the directory a dump is
    named decides the server it reads as well as the certificates it shows:
    one for a scratch box, or any other backend, would dump that, and the
    restore would put it into the new box. Raises `table.StateError` where
    either directory holds no bundle or an empty one (`state.connection`), and
    where the two name different endpoints.
    """
    dumped = table.endpoint(state.connection(named).url)
    served = table.endpoint(state.connection(slot).url)
    if dumped != served:
        raise table.StateError(
            f'the dump bundle in {named} reaches {dumped}, and the slot in {slot} reaches {served}: a replacement '
            "dumps the box the slot's backend is, so the bundle for its dump names the same endpoint"
        )
