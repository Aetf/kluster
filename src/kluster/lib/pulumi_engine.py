"""The Pulumi engine's own vocabulary: the tokens it writes into its state, its exports and its events.

Beside them is the one variable every run that takes `--event-log` needs. A flag
or a variable that configures a run stays with the code that builds that run.

Each value is the engine's, spelled as the pinned release spells it, and none
stands in for an upstream defect: removing a workaround layer that reads one
removes nothing here.
"""

from __future__ import annotations

from typing import cast

#: The key under which a property value names its special kind: a secret, an
#: asset, an archive or a resource reference (`sig.Key`,
#: sdk/go/common/resource/sig). A map carrying it is a value of that kind, not
#: an object of properties.
SIGNATURE_KEY = '4dabf18193072939515e22adb298388d'

#: The kind under `SIGNATURE_KEY` that makes a value a secret (`sig.Secret`).
#: A checkpoint carries the secret's value encrypted beside it as
#: `ciphertext`; `pulumi stack export --show-secrets` carries it decrypted,
#: JSON-encoded, as `plaintext`; an engine event carries what it shows of it.
SECRET_SIGNATURE = '1b47061264138c4ac30d75fd1eb44270'

#: The fields of a resource's state that say where its registration sits. They
#: move with every edit above it, and with the paths of the interpreter, the SDK
#: and the CLI that a trace runs through, so with every release of those.
POSITIONS = frozenset({'sourcePosition', 'stackTrace'})

#: The type of the resource every stack has, whose outputs are the stack's.
STACK_TYPE = 'pulumi:pulumi:Stack'

#: The events that open a resource's step and that close it, as its end or as
#: its failure. An event carries its kind as the key of its body
#: (`apitype.EngineEvent`, sdk/go/common/apitype).
STEP_STARTED = 'resourcePreEvent'
STEP_ENDED = ('resOutputsEvent', 'resOpFailedEvent')

#: The operation of a step that leaves its resource as it is (`OpSame`,
#: pkg/resource/deploy).
SAME = 'same'

#: The variable the CLI registers its debug commands and flags under, among
#: them `--event-log` (`env.DebugCommands`, sdk/go/common/env). The CLI reads
#: it as true when it is `1`, or `true` in any letter case (`BoolValue.Value`,
#: sdk/go/common/util/env); otherwise the flag is unknown and the run fails.
DEBUG_COMMANDS_ENV = 'PULUMI_DEBUG_COMMANDS'


def is_secret(value: object) -> bool:
    """Whether `value` is a secret envelope, in a checkpoint, an export or an engine event."""
    return isinstance(value, dict) and cast('dict[str, object]', value).get(SIGNATURE_KEY) == SECRET_SIGNATURE
