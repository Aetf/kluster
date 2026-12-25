"""Which resources of `physical` a rebuild changes, read off the component types that hold them.

`SCOPE` matches every resource the rebuild changes and nothing else
(operations.md §3.5): the cloud nodes with what hangs off them, the node
volumes' attachments, the day-1 chain, the worker's domain and image, its
system disk, pool disk and seed, each by its name, and the stack's outputs. It
names the components `CloudNodes`, `NodeVolume`, `TalosDay1` and `HomelabHost`
themselves as well, since a component's registered outputs change with what it
holds, and anchors on `::` before each type, since each sits at the top of the
stack.

The targets of steps 1, 2, 4 and 5 are patterns over the same types, each
with the count its step holds the list to before it acts (`Targets`). A
script imports no component (style/pulumi.md, "Layering"), so the types are
spelled here, and `tests/test_drill.py` holds each pattern to the URNs the
`physical` program registers.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, cast

from kluster import conventions
from kluster.lib import pulumi_engine

CLOUD_NODES = 'kluster:cloud:CloudNodes'
NODE_VOLUME = 'kluster:cloud:NodeVolume'
TALOS_DAY1 = 'kluster:talos:TalosDay1'
HOMELAB_HOST = 'kluster:homelab:HomelabHost'
#: The worker's Talos image, a dynamic resource, by the name its type ends in.
FACTORY_IMAGE = 'FactoryImage'

#: The worker's image, its system disk and the disk its volume pool is on, by their logical names.
WORKER_IMAGE = f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}-nocloud'
WORKER_DISK = f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}-disk'
WORKER_POOL_DISK = f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}-pool-disk'
#: The worker's domain, by its logical name and its name in libvirt, which are one.
WORKER_DOMAIN = f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}'
#: The volume a new system disk boots its configuration from, replaced with it.
WORKER_SEED = f'{conventions.CLUSTER_NAME}-{conventions.HOMELAB_NODE}-seed'


def _type(token: str) -> str:
    return re.escape(token)


SCOPE = re.compile(
    '|'.join(
        (
            rf'::{_type(CLOUD_NODES)}(\$|::)',
            rf'::{_type(NODE_VOLUME)}(::|\$oci:Core/volumeAttachment:)',
            rf'::{_type(TALOS_DAY1)}(\$|::)',
            rf'::{_type(HOMELAB_HOST)}(::|\$libvirt:index/domain:)',
            rf'::{_type(HOMELAB_HOST)}\$libvirt:index/volume:Volume::'
            rf'({"|".join(re.escape(name) for name in (WORKER_DISK, WORKER_POOL_DISK, WORKER_SEED))})$',
            rf'{FACTORY_IMAGE}::{re.escape(WORKER_IMAGE)}$',
            rf'{_type(pulumi_engine.STACK_TYPE)}::',
        )
    )
)


@dataclass(frozen=True)
class Targets:
    """A step's targets: the pattern over `physical`'s URNs, and how many it must find."""

    pattern: re.Pattern[str]
    count: int

    def of(self, urns: Sequence[str]) -> list[str]:
        return [urn for urn in urns if self.pattern.search(urn)]


#: Step 1: the day-1 chain, one `ConfigurationApply` per node, the
#: `Bootstrap` and the `Kubeconfig`.
DAY1 = Targets(re.compile(rf'::{_type(TALOS_DAY1)}\$talos:'), len(conventions.ALL_NODES) + 2)

#: Step 2: the worker's disks. The volumes of the pool disk go with the
#: cluster whose objects name them, so a rebuilt worker starts on an empty one.
DISKS = Targets(re.compile(rf'::({re.escape(WORKER_DISK)}|{re.escape(WORKER_POOL_DISK)})$'), 2)

#: Step 4: the backend sets, whose count `LOSS` scales with.
BACKEND_SETS = re.compile(r'\$oci:NetworkLoadBalancer/backendSet:BackendSet::')


def loss(backend_sets: int) -> Targets:
    """Step 4: the instances, the dedicated VIP's reserved address, the attachments, and each node's backends.

    One backend per cloud node in each of the `backend_sets`.
    """
    nodes = len(conventions.CLOUD_NODES)
    return Targets(
        re.compile(
            rf'::{_type(CLOUD_NODES)}\$oci:(Core/instance:Instance|Core/publicIp:PublicIp'
            rf'|NetworkLoadBalancer/backend:Backend)::|::{_type(NODE_VOLUME)}\$oci:Core/volumeAttachment:VolumeAttachment::'
        ),
        nodes + 1 + len(conventions.NODE_VOLUMES) + nodes * backend_sets,
    )


#: Step 4's readings: what leaves state once the refresh has read the loss.
LEFT_STATE = re.compile(
    rf'::{_type(CLOUD_NODES)}\$oci:Core/instance:Instance::'
    rf'|::{_type(NODE_VOLUME)}\$oci:Core/volumeAttachment:VolumeAttachment::'
)
#: ... and what stays: the reserved IP and the backends.
STAYED = re.compile(rf'::{_type(CLOUD_NODES)}\$oci:(Core/publicIp:PublicIp|NetworkLoadBalancer/backend:Backend)::')

#: Step 5: the worker's image and disks, replaced.
WORKER = Targets(re.compile(rf'::{re.escape(WORKER_IMAGE)}$|{DISKS.pattern.pattern}'), 1 + DISKS.count)

#: Step 5: the worker's domain, which the replacement of its disks replaces.
DOMAIN = Targets(re.compile(rf'\$libvirt:index/domain:Domain::{re.escape(WORKER_DOMAIN)}$'), 1)


def urns(show_urns: str) -> list[str]:
    """Every URN `pulumi stack --show-urns` printed."""
    return [match[1] for line in show_urns.splitlines() if (match := re.search(r'URN: (urn:\S+)$', line))]


def resources(export: str) -> list[dict[str, Any]] | None:
    """Every resource a `pulumi stack export` lists; None where what it printed is not an export."""
    try:
        document = json.loads(export)
    except ValueError:
        return None
    if not isinstance(document, dict):
        return None
    deployment = cast('dict[str, Any]', cast('dict[str, Any]', document).get('deployment') or {})
    return cast('list[dict[str, Any]]', deployment.get('resources') or [])


def standing(listed: Sequence[dict[str, Any]]) -> list[str]:
    """Every URN the state holds a resource for, the original of a replacement that waits for its delete left out."""
    return [str(resource.get('urn')) for resource in listed if not resource.get('delete')]


def held_domain(listed: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The worker's domain, where the state holds one that was made and not deleted. Its `id` is its UUID in libvirt.

    A replacement that deleted the old domain and did not get the new one made
    leaves the old one in state, marked `pendingReplacement`.
    """
    left = [each for each in listed if not each.get('pendingReplacement')]
    urns = DOMAIN.of(standing(left))
    return next((each for each in left if each.get('urn') in urns), None)


def made_before(listed: Sequence[dict[str, Any]], urns: Collection[str], moment: dt.datetime) -> list[str]:
    """Those of `urns` whose resource was made before `moment`, or whose state records no time, as of an adopted one."""
    return [
        str(resource.get('urn'))
        for resource in listed
        if resource.get('urn') in urns
        and not resource.get('delete')
        and ((made := resource.get('created')) is None or dt.datetime.fromisoformat(str(made)) < moment)
    ]


def displayed(resource: dict[str, Any]) -> object:
    """The display name a resource's state records, or None."""
    return cast('dict[str, Any]', resource.get('outputs') or {}).get('displayName')


def ocid(listed: Sequence[dict[str, Any]], kind: str, display_name: str) -> list[str]:
    """The identifier `physical`'s state records for each resource of `kind` and `display_name`."""
    return [
        str(resource.get('id'))
        for resource in listed
        if resource.get('type') == kind and displayed(resource) == display_name
    ]


def domains(listed: Sequence[dict[str, Any]], kind: str, display_names: Collection[str]) -> frozenset[str]:
    """The availability domain of each resource of `kind` among `display_names`, as its state records it."""
    return frozenset(
        str(found)
        for resource in listed
        if resource.get('type') == kind
        and displayed(resource) in display_names
        and (found := cast('dict[str, Any]', resource.get('outputs') or {}).get('availabilityDomain'))
    )


def planned(preview: str) -> list[tuple[str, str]] | None:
    """The operation and the URN of every step that a `pulumi` preview under `--json` plans, less those that change nothing; None where it printed no plan."""
    try:
        document = json.loads(preview)
    except ValueError:
        return None
    if not isinstance(document, dict) or not isinstance(steps := cast('dict[str, Any]', document).get('steps'), list):
        return None
    return [
        (str(step.get('op')), str(step.get('urn')))
        for step in cast('list[dict[str, Any]]', steps)
        if step.get('op') != pulumi_engine.SAME
    ]


def outside_scope(preview: str) -> list[str] | None:
    """The URN of every step a preview plans outside `SCOPE`; None where it printed no plan."""
    steps = planned(preview)
    return None if steps is None else [urn for _, urn in steps if not SCOPE.search(urn)]
