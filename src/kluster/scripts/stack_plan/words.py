"""The words by which a run says that a later `up` of the deploy chain may stand down, and how one is said.

A plan that says "nothing to write" holds until an apply ahead of its `up`
changes what the plan read. Two words of a plan say that such a change does not
reach another stack:

-   `outputs=kept` (`outputs`): an `up` of this stack leaves every output of it
    as the state holds it, so whoever read them read what they will be;
-   `reads-cluster=false` (`reads_cluster`): the plan of this stack asked the
    cluster nothing that `k8s-base` can move, so an apply of `k8s-base`, which
    publishes no output, leaves it as it is.

Both are read off the event log of the preview that gave the plan's answer. A
third, of an apply, is `kluster.scripts.handed_down`'s.

**A word is only ever positive.** An `up` that stands down on a wrong one is a
deploy that did not happen in a run that is green, and an `up` that runs for want
of one costs a minute. So whatever is unknown, missing, secret, unreadable or
of a shape this module does not know gives no word (`say`), and each answer is a
list of what is known to be harmless, with everything else counted against it.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from kluster.lib import Refused, pulumi_engine
from kluster.scripts.stack_plan import event_log

log = logging.getLogger(__name__)

#: What the engine writes in place of a value it does not know, in a state and
#: in an event (`UnknownStringValue`, sdk/go/common/resource/plugin/rpc.go).
UNKNOWN = '04da6b54-80e4-46f7-96ec-b56ff0331ba9'

#: The type of the resource that reads another stack's outputs.
STACK_REFERENCE = 'pulumi:pulumi:StackReference'

#: What the type of every provider begins with.
PROVIDERS = 'pulumi:providers:'

#: What the type of every component of this repository begins with. A component
#: asks nothing by itself: what it asks is a resource of its own.
COMPONENTS = 'kluster:'

#: The providers that know no cluster.
CLUSTERLESS = frozenset({f'{PROVIDERS}cloudflare', f'{PROVIDERS}random'})

#: The provider of every object of the cluster, those of the package `crds`
#: among them, which is an extension of it (framework/pulumi.md §4).
KUBERNETES = f'{PROVIDERS}kubernetes'

#: The release of that provider whose code was read for what it asks the cluster
#: (`_plain`). A program under another one gives no word until that is read.
KUBERNETES_READ = '4.35.2'

#: The annotation that has the provider's diff ask the cluster whether a Job is
#: ready (`Diff`, provider/pkg/provider/provider.go in pulumi-kubernetes v4.35.2).
REPLACE_UNREADY = 'pulumi.com/replaceUnready'


@dataclass(frozen=True)
class ReadChart:
    """A chart whose templates were read, at one digest, and ask the cluster nothing that `k8s-base` can move."""

    #: The chart's resource, by its URN from the types on.
    resource: str
    #: The `<name>` of the pin the resource installs, `versions:chart-<name>`.
    pin: str
    #: What was read. The entry counts only while the pin holds it, so a bump
    #: takes the word away until the new chart is read.
    digest: str


#: The provider renders a chart against the cluster, so one that is not here
#: counts as asking it. **What to read of a chart**: each `lookup` and each
#: `.Capabilities` of its templates, under the values its component sets.
CHARTS = (
    ReadChart(
        resource='kluster:apps:Runners$kubernetes:helm.sh/v4:Chart::runners',
        pin='gha-runner-scale-set',
        # It looks up the controller's Deployment, only where
        # `controllerServiceAccount` lacks a name or a namespace, and the
        # component gives both. It asks for the server's minor release, only
        # for a container mode `dind`, and the component sets no mode;
        # `up-physical` alone moves that release.
        digest='sha256:2ae7e43db61047aa3c4182e73c8f58ace35e796fa07d41b64fb3c39e81e1f365',
    ),
)


def say(subject: str, name: str, answer: Callable[[], str]) -> None:
    """Write `<name>=<word>` as an output of the step where `answer` gives a word; otherwise log why not, and write nothing.

    The file is the one `GITHUB_OUTPUT` names. Whatever stops the answer stops
    only the word: nothing is raised.
    """
    try:
        word = answer()
        if target := os.environ.get('GITHUB_OUTPUT'):
            with Path(target).open('a', encoding='utf-8') as file:
                _ = file.write(f'{name}={word}\n')
        log.info('%s says %s=%s', subject, name, word)
    except Refused as exc:
        log.info('%s gives no word for `%s`: %s', subject, name, exc)
    except Exception as exc:  # noqa: BLE001 -- the caller's own answer stands, and this text could quote a value
        log.warning('%s gives no word for `%s`: %s', subject, name, type(exc).__name__)


def require_same(before: Mapping[str, object], after: Mapping[str, object]) -> None:
    """Refuse two readings of a stack's outputs that do not show each of them known and unchanged, naming keys alone.

    Refuses a side that holds none: a stack that somebody reads has outputs, so
    that side was not read.
    """
    if not before or not after:
        raise Refused('one side holds no output')
    moved = [
        key
        for key in sorted(before.keys() | after.keys())
        if key not in before
        or key not in after
        or (was := json.dumps(before[key], sort_keys=True)) != json.dumps(after[key], sort_keys=True)
        or UNKNOWN in was
    ]
    if moved:
        raise Refused(f'these outputs changed, or are unknown: {", ".join(moved)}')


def outputs(events: Sequence[event_log.Event]) -> str:
    """`kept`, from the events of a preview that leaves every output of its stack as the state holds it.

    A secret compares equal whatever it holds, so an output with one in it is
    refused.
    """
    ends = [
        step for step in event_log.steps(events, pulumi_engine.STEP_OUTPUTS) if step.types == [pulumi_engine.STACK_TYPE]
    ]
    # The stack's first such event is of its registration, and repeats the old
    # outputs. What the program registers is in the second.
    if len(ends) < 2:
        raise Refused('the event log does not have the outputs the program registers')
    before, after = (_outputs(side) for side in (ends[-1].old, ends[-1].new))
    if secret := [key for key, value in after.items() if _holds_a_secret(value)]:
        raise Refused(f'these outputs are secret: {", ".join(sorted(secret))}')
    require_same(before, after)
    return 'kept'


def _outputs(state: Mapping[str, object] | None) -> Mapping[str, object]:
    found = None if state is None else state.get('outputs')
    if not isinstance(found, dict):
        raise Refused('the event log does not have the outputs of the stack')
    return cast('dict[str, object]', found)


def _holds_a_secret(value: object) -> bool:
    if isinstance(value, dict):
        entry = cast('dict[str, object]', value)
        return pulumi_engine.is_secret(entry) or any(_holds_a_secret(inner) for inner in entry.values())
    return isinstance(value, list) and any(_holds_a_secret(inner) for inner in cast('list[object]', value))


def reads_cluster(stack: str, events: Sequence[event_log.Event]) -> str:
    """`false`, from the events of a preview of `stack` whose every resource is known to ask the cluster nothing that `k8s-base` can move.

    The step that extends the Kubernetes provider with a package's schemas is
    passed over (`event_log.steps`): it hands over what the package carries, and
    asks no cluster (`Parameterize`, provider_parameterize.go in
    pulumi-kubernetes at `KUBERNETES_READ`). What a program asks by a function,
    and not by a resource, is in no event: no stack program asks the cluster so
    (framework/pulumi.md §3.1).
    """
    planned = event_log.steps(events, pulumi_engine.STEP_STARTED, pulumi_engine.STEP_OUTPUTS)
    if not any(step.types == [pulumi_engine.STACK_TYPE] for step in planned):
        raise Refused('the event log does not have the stack')
    asking = dict.fromkeys(step.urn for step in planned if not _asks_nothing(stack, step))
    if asking:
        raise Refused(f'{len(asking)} of its resources may ask the cluster, {next(iter(asking))} first')
    return 'false'


def _asks_nothing(stack: str, step: event_log.Step) -> bool:
    """Whether planning `step` is known to ask the cluster nothing that `k8s-base` can move."""
    kind = step.types[-1]
    state = step.new or {}
    if kind == KUBERNETES:
        inputs = state.get('inputs')
        return isinstance(inputs, dict) and cast('dict[str, object]', inputs).get('version') == KUBERNETES_READ
    if kind in (pulumi_engine.STACK_TYPE, STACK_REFERENCE) or kind.startswith(PROVIDERS):
        return True
    if not state.get('custom'):
        return kind.startswith(COMPONENTS) or _read(stack, step.urn)
    # A create and an update are tried on the server, and a read is one.
    if step.op != pulumi_engine.SAME:
        return False
    provider = str(state.get('provider')).split('::')
    if len(provider) < 4:
        return False
    keeper = provider[2].split('$')[-1]
    return keeper in CLUSTERLESS or (keeper == KUBERNETES and _plain(kind, state.get('inputs')))


def _plain(kind: str, inputs: object) -> bool:
    """Whether a resource of the Kubernetes provider is one object, which its diff compares with the state alone.

    Such an object's type is its own `apiVersion` and `kind`. That of a Helm
    release or of a patch is not.

    The provider asks the cluster two things of every object (`Check` and `Diff`,
    provider.go in pulumi-kubernetes at `KUBERNETES_READ`), and neither has an
    `up` write what the plan did not say. **Whether its kind is namespaced**,
    which no definition can change. **The API server's OpenAPI schema**, in which
    the definitions of `k8s-base` are:

    -   the diff takes from it only the patch strategy and the merge key by which
        it pairs the entries of a list. The schema of a built-in kind is the
        server's release, which `up-physical` alone moves. A definition has no
        field for either, and its list-map keys are not read. Only the owners in
        an object's metadata have a key, which the server publishes or leaves out
        by the definition. So a definition can change how they are paired, and
        the `up` would then send again what the object has;
    -   the check validates the inputs with it and drops what it finds, unless
        the provider is told to reject unknown resources, which no program here
        does.

    A default that a definition gains changes the live object, and the diff reads
    the one that the state recorded.
    """
    if not isinstance(inputs, dict):
        return False
    declared = cast('dict[str, object]', inputs)
    version, metadata = str(declared.get('apiVersion')), declared.get('metadata')
    module = version if '/' in version else f'core/{version}'
    if kind.partition(':')[2] != f'{module}:{declared.get("kind")}' or not isinstance(metadata, dict):
        return False
    annotations = cast('dict[str, object]', metadata).get('annotations', {})
    # A secret or an unknown in the place of either map hides what is in it.
    return (
        pulumi_engine.SIGNATURE_KEY not in metadata
        and isinstance(annotations, dict)
        and not {pulumi_engine.SIGNATURE_KEY, REPLACE_UNREADY} & cast('dict[str, object]', annotations).keys()
    )


def _read(stack: str, urn: str) -> bool:
    """Whether `urn` is a chart of `CHARTS` whose pin holds the digest that was read."""
    return any(
        urn.split('::', 2)[2] == chart.resource and _pinned(stack, chart.pin) == chart.digest for chart in CHARTS
    )


def _pinned(stack: str, chart: str) -> str | None:
    # Imported here: it needs packages past the standard library, which a run of
    # the command by its path does not have.
    from kluster.lib import versions

    return versions.Versions(versions.read_versions(stack=stack)).chart[chart].digest
