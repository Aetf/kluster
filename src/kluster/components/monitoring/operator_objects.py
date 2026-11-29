"""The VictoriaMetrics operator's objects, declared untyped while the type check cannot afford the generated SDK for them.

**The cost.** `pulumi_crds.operator`, the package `sdks/crds` generates for
`operator.victoriametrics.com`, imports, but it is by far the largest group
of the SDK, its generated `Args` and output types running to tens of
megabytes. A tree whose components declare
the operator's kinds through those classes makes basedpyright evaluate them,
and under `HEAP_MB` (`kluster.scripts.typecheck`, 7168 MiB) that run empties
its type cache dozens of times, which the gate refuses; it runs clean under a
heap of 9 to 10 GiB, a need every type check would carry, CI's included.
What the classes would check is thin besides: basedpyright reads the
parameter types of the nested `Args` as unknown, so it holds a spec's field
names and not their values.

**The layer** is this module and nothing else: `operator_object` declares an
object of the group as a `pulumi_kubernetes.apiextensions.CustomResource`,
whose spec is the definition's own JSON, spelled as the operator reads it. It
registers under `type_token(kind)`,
`kubernetes:operator.victoriametrics.com/v1beta1:<kind>`: the token the SDK's
class names as an alias of its own `crds:` one, as every class of that SDK
does, so a stack's state follows the object to the class with nothing added at
the call.

**Removal**: once a type check of the tree that declares these objects
through `pulumi_crds.operator.v1beta1` keeps its cache under `HEAP_MB`, each
call becomes the SDK class of its kind, its spec the class's `Args`, and this
module goes, with each caller (this component, the `VMRule` of a database's
drill in `components.apps.database`, of Authelia's canary and of immich's
watchdog), the lookups by `type_token` in the tests that read them, and the
check in `tests/test_monitoring.py` of each spec against its definition, which
the class's `Args` then make.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import pulumi
import pulumi_kubernetes as k8s

__all__ = ('API_VERSION', 'OperatorKind', 'operator_object', 'type_token')

#: The group and version every kind declared here is served at.
API_VERSION = 'operator.victoriametrics.com/v1beta1'

#: The kinds declared through here: the monitoring component's, and the
#: `VMRule` a component declares beside its CronJob.
type OperatorKind = Literal['VMAlertmanagerConfig', 'VMNodeScrape', 'VMPodScrape', 'VMRule', 'VMSingle']


def type_token(kind: OperatorKind) -> str:
    """The type an object of `kind` declared here registers under."""
    return f'kubernetes:{API_VERSION}:{kind}'


def operator_object(
    resource_name: str,
    *,
    kind: OperatorKind,
    metadata: k8s.meta.v1.ObjectMetaArgs,
    spec: Mapping[str, Any],
    opts: pulumi.ResourceOptions | None = None,
) -> k8s.apiextensions.CustomResource:
    """An object of the operator's group, its spec written as the definition spells it."""
    return k8s.apiextensions.CustomResource(
        resource_name,
        api_version=API_VERSION,
        kind=kind,
        metadata=metadata,
        spec=dict(spec),
        opts=opts,
    )
