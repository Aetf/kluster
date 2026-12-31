"""The VictoriaMetrics operator's objects, declared untyped while the type check cannot afford the generated SDK for them.

**The cost.** `sdks/crds` holds nothing of `operator.victoriametrics.com`. With
the group's definitions in it, its package there, `pulumi_crds.operator`, is by
far the largest, its generated `Args` and output types running to tens of
megabytes. A tree whose components declare the operator's kinds through those
classes makes basedpyright evaluate them,
which has not been shown to fit under `HEAP_MB` (`kluster.scripts.typecheck`):
measured under a smaller heap than that, the run emptied its type cache dozens
of times, which the gate refuses, and it ran clean under 9 to 10 GiB, a need
every type check would carry, CI's included.
What the classes would check is thin besides: basedpyright reads the
parameter types of the nested `Args` as unknown, so it holds a spec's field
names and not their values.

**The layer** is this module and nothing else: `operator_object` declares an
object of the group as a `pulumi_kubernetes.apiextensions.CustomResource`,
whose spec is the definition's own JSON, spelled as the operator reads it, at
the version the operator serves its kind at (`api_version`). It registers
under `type_token(kind)`, `kubernetes:operator.victoriametrics.com/<version>:<kind>`:
the token the SDK's class would name as an alias of its own `crds:` one, as
every class of that SDK does, so a stack's state follows the object to the
class with nothing added at the call.

**Removal**: once a type check of the tree that declares these objects
through the classes of `pulumi_crds.operator` keeps its cache under `HEAP_MB`,
the definitions of these kinds join the SDK's list, which puts their schemas
in the state of each stack that uses the SDK (docs/framework/pulumi.md §4).
Every call of `operator_object`, in whichever component, becomes the SDK class
of its kind, its spec the class's `Args`, and this module goes, with the lookups
by `type_token` in the tests that read them, and the check in
`tests/test_monitoring.py` of each spec against its definition, which the
class's `Args` then make.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import pulumi
import pulumi_kubernetes as k8s

__all__ = ('GROUP', 'OperatorKind', 'api_version', 'operator_object', 'type_token')

#: The group every kind declared here belongs to.
GROUP = 'operator.victoriametrics.com'

#: The kinds declared through here.
type OperatorKind = Literal[
    'VLAgent',
    'VLSingle',
    'VMAlertmanagerConfig',
    'VMNodeScrape',
    'VMPodScrape',
    'VMRule',
    'VMSingle',
    'VMStaticScrape',
]


def api_version(kind: OperatorKind) -> str:
    """The group and version the operator serves `kind` at, the one version its definition declares.

    VictoriaLogs' kinds are served at `v1` and VictoriaMetrics' at `v1beta1`
    (`packages/crds/crds.yaml`, the operator's definitions at v0.74.0).
    """
    match kind:
        case 'VLAgent' | 'VLSingle':
            return f'{GROUP}/v1'
        case 'VMAlertmanagerConfig' | 'VMNodeScrape' | 'VMPodScrape' | 'VMRule' | 'VMSingle' | 'VMStaticScrape':
            return f'{GROUP}/v1beta1'


def type_token(kind: OperatorKind) -> str:
    """The type an object of `kind` declared here registers under."""
    return f'kubernetes:{api_version(kind)}:{kind}'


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
        api_version=api_version(kind),
        kind=kind,
        metadata=metadata,
        spec=dict(spec),
        opts=opts,
    )
