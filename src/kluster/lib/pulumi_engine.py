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

#: The kinds of the engine's events. An event carries its kind as the key of
#: its body (`apitype.EngineEvent`, sdk/go/common/apitype). One opens a
#: resource's step, and one of two closes it: the event with the outputs the
#: step left, or its failure.
STEP_STARTED = 'resourcePreEvent'
STEP_OUTPUTS = 'resOutputsEvent'
STEP_ENDED = (STEP_OUTPUTS, 'resOpFailedEvent')
#: A message beside the steps: the engine's own, a provider's or the program's.
DIAGNOSTIC = 'diagnosticEvent'
#: The engine's count of a run's steps by operation, written once they are
#: over. It leaves some steps out, `OLD_COPY_DELETE` among them.
SUMMARY = 'summaryEvent'

#: The operation of a step that leaves its resource as it is (`OpSame`,
#: pkg/resource/deploy).
SAME = 'same'

#: The step that hands a provider the schemas of a package that extends it, once
#: for the first resource of that package (`ExtensionParameterizeStep`,
#: https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/deploy/step.go#L1906-L1971).
#: It is of no resource: its URN is empty, and it has no state on either side.
EXTEND_PARAMETERIZE = 'extend-parameterize'

#: The delete of a replaced resource's old copy, which no summary counts. The
#: engine counts a step only where its `Logical` is true
#: (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/engine/update.go#L1682-L1704),
#: and of a replacement's steps that is the `replace` alone: this delete's is
#: false (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/deploy/step.go#L718).
#: A replacement cut between its create and this delete leaves the old copy in
#: the state, marked for deletion, and the next run plans the delete with no
#: `replace` beside it
#: (https://github.com/pulumi/pulumi/blob/v3.281.0/pkg/resource/deploy/step_generator.go#L2525-L2577),
#: so a preview that plans nothing else counts no change.
OLD_COPY_DELETE = 'delete-replaced'

#: The variable the CLI registers its debug commands and flags under, among
#: them `--event-log` (`env.DebugCommands`, sdk/go/common/env). The CLI reads
#: it as true when it is `1`, or `true` in any letter case (`BoolValue.Value`,
#: sdk/go/common/util/env); otherwise the flag is unknown and the run fails.
DEBUG_COMMANDS_ENV = 'PULUMI_DEBUG_COMMANDS'


def is_secret(value: object) -> bool:
    """Whether `value` is a secret envelope, in a checkpoint, an export or an engine event."""
    return isinstance(value, dict) and cast('dict[str, object]', value).get(SIGNATURE_KEY) == SECRET_SIGNATURE
