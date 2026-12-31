"""The pod that mounts a claim: `pod` writes it, from what the component declares and what it mounts.

What a claim asks of the pod that mounts it is the claim's to say, and `pod`
writes all of it (declarative/workloads.md §2). A component hands the claim
itself, under the name its containers mount it by, and states none of this:

-   **its volume**, and for a read-only `storage.NasClaim`, the read-only flag on
    the volume and on every container and init-container mount of it;
-   **its hold** (`constraints`): the home site for a claim on the NAS, and
    for a claim on a node that node, which the scheduler reads from the
    volume, so the pod runs at the held priority and states no affinity for
    it. The hold of the GPU a pod requests is written beside them;
-   for a `storage.Claim`, **the user it runs as**, which its movers share, **the
    label** a restore's mover finds the pod's node by, on the template alone,
    since a workload's selector cannot change, and **the blockio class**
    `conventions.ETCD_DISK_WRITER`, which caps what the pod writes to the
    disk etcd shares where its node is a control plane (cluster/nodes.md
    §1.2). A node volume and the NAS are disks of their own, so the pod of
    another kind of claim is in no class.

So the constraints a component writes are the ones it declares, and it writes
them once. `pod`'s first parameter takes them and has no default: a pod that
is free says so (`kluster.lib.k8s.UNCONSTRAINED`).

Beside those, every pod written here declines a service account token, so it
is one that does not speak to Kubernetes, and gives its volumes to the group
of the user it runs as (cluster/storage.md §2).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence

import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import GPU_HOLD, storage
from kluster.components.gpu import GpuPodFields, GpuRequest
from kluster.lib.k8s import Constraints, restricted_pod

__all__ = ('Mounted', 'pod')

#: What a pod mounts under one of its volumes' names: a claim, as its call
#: returned it, a ConfigMap the component declares, or a source of Kubernetes'
#: own, for a Secret, an empty directory, a claim that lives as long as the
#: pod, or a ConfigMap of which the pod mounts chosen keys. A claim's name is
#: none of them, since a volume written from a name leaves out what the claim
#: asks of the pod, and ruff refuses the source that takes one
#: (`pyproject.toml`).
type Mounted = (
    storage.Claim
    | storage.NasClaim
    | storage.NodeVolumeClaim
    | k8s.core.v1.ConfigMap
    | k8s.core.v1.ConfigMapVolumeSourceArgs
    | k8s.core.v1.SecretVolumeSourceArgs
    | k8s.core.v1.EmptyDirVolumeSourceArgs
    | k8s.core.v1.EphemeralVolumeSourceArgs
)


def pod(
    constraints: Constraints,
    *,
    labels: Mapping[str, str],
    volumes: Mapping[str, Mounted],
    containers: Sequence[k8s.core.v1.ContainerArgs],
    init_containers: Sequence[k8s.core.v1.ContainerArgs] | None = None,
    gpu: GpuRequest | None = None,
    user: int | None = None,
    group: int | None = None,
    enable_service_links: bool | None = None,
    host_aliases: Sequence[k8s.core.v1.HostAliasArgs] | None = None,
    termination_grace_period_seconds: int | None = None,
) -> k8s.core.v1.PodTemplateSpecArgs:
    """The template of a pod that mounts a claim, with everything the claims and the GPU ask of it.

    The fields passed on to the pod's spec are named one by one rather than
    taken as free keyword arguments, so the call stays strictly typed.

    :param constraints: What the component declares of the nodes the pod may
        run on, and nothing of what it mounts or requests.
    :param labels: The workload's own labels of its pod.
    :param volumes: What the pod mounts, by the name its containers mount it
        by, in the order the pod lists its volumes.
    :param gpu: The GPU, where a container of the pod requests it. The
        container takes its `resources`.
    :param user: The user the pod runs as where it mounts no `storage.Claim`, or
        `None` for the image's. Refused beside a `storage.Claim`, whose `uid` it is.
    :param group: The group the pod runs in, where it is not its user's
        number. The volumes are given to the user's number all the same,
        which a claim's movers run in.

    A second `storage.Claim` is refused: a pod carries one claim's label, and runs as
    the user of one claim's movers. A read-only `storage.NasClaim` sets
    `read_only=True` on its volume and on every container and init-container
    mount of it; a mount of such a volume that sets `read_only` itself is
    refused, since the claim already decides it, as is a deferred mount input
    that cannot be read at declaration time.
    """
    mounted = [it for it in volumes.values() if isinstance(it, storage.Claim)]
    if len(mounted) > 1:
        raise ValueError(f'a pod mounts one `Claim` at most, and this one {", ".join(it.name for it in mounted)}')
    claim = mounted[0] if mounted else None
    if claim is not None and user is not None:
        raise ValueError(f'the pod that mounts {claim.name!r} runs as the user its movers do, so it names none')

    read_only_nas = frozenset(name for name, it in volumes.items() if isinstance(it, storage.NasClaim) and it.read_only)
    resolved_containers = _containers(containers, read_only_nas)
    resolved_init_containers = None if init_containers is None else _containers(init_containers, read_only_nas)

    for it in volumes.values():
        if isinstance(it, storage.Claim | storage.NasClaim | storage.NodeVolumeClaim):
            constraints &= it.constraints
    if gpu is not None:
        constraints &= GPU_HOLD
    runs_as = user if claim is None else claim.uid
    return k8s.core.v1.PodTemplateSpecArgs(
        metadata=k8s.meta.v1.ObjectMetaArgs(
            labels={**labels, **(claim.pod_labels if claim else {})},
            annotations=dict(conventions.ETCD_DISK_WRITER.pod_annotation) if claim else None,
        ),
        spec=k8s.core.v1.PodSpecArgs(
            automount_service_account_token=False,
            enable_service_links=enable_service_links,
            termination_grace_period_seconds=termination_grace_period_seconds,
            **constraints.pod_fields(),
            host_aliases=host_aliases,
            **(gpu.pod_fields() if gpu else GpuPodFields(resource_claims=None)),
            security_context=restricted_pod(runs_as, group=group, fs_group=runs_as),
            init_containers=resolved_init_containers,
            containers=resolved_containers,
            volumes=[_volume(name, it) for name, it in volumes.items()],
        ),
    )


def _containers(
    containers: Sequence[k8s.core.v1.ContainerArgs],
    read_only_nas: frozenset[str],
) -> Sequence[k8s.core.v1.ContainerArgs]:
    """Copies of `containers` with `read_only=True` carried onto each mount of a volume in `read_only_nas`."""
    if not read_only_nas:
        return containers
    return [_container(it, read_only_nas) for it in containers]


def _container(
    container: k8s.core.v1.ContainerArgs,
    read_only_nas: frozenset[str],
) -> k8s.core.v1.ContainerArgs:
    """`container` with `read_only=True` carried onto each mount of a volume in `read_only_nas`."""
    raw_mounts = container.volume_mounts
    if raw_mounts is None:
        return container
    if not isinstance(raw_mounts, Sequence):
        raise ValueError(
            'a pod that mounts a read-only `NasClaim` takes concrete `volume_mounts`, not a deferred input'
        )
    updated: list[k8s.core.v1.VolumeMountArgs] = []
    changed = False
    for mount in raw_mounts:
        if not isinstance(mount, k8s.core.v1.VolumeMountArgs):
            raise ValueError(
                'a pod that mounts a read-only `NasClaim` takes concrete `VolumeMountArgs`, not a deferred input'
            )
        if not isinstance(mount.name, str):
            raise ValueError('a pod that mounts a read-only `NasClaim` takes a string mount name, not a deferred input')
        if mount.name in read_only_nas:
            if mount.read_only is not None:
                raise ValueError(
                    f'the mount of {mount.name!r} takes its read-only flag from its `NasClaim`, so it names none'
                )
            copied = copy.copy(mount)
            copied.read_only = True
            updated.append(copied)
            changed = True
        else:
            updated.append(mount)
    if not changed:
        return container
    copied_container = copy.copy(container)
    copied_container.volume_mounts = updated
    return copied_container


def _volume(name: str, mounted: Mounted) -> k8s.core.v1.VolumeArgs:
    """The volume `name` of a pod, over what it mounts."""
    match mounted:
        case storage.Claim() | storage.NasClaim() | storage.NodeVolumeClaim():
            return k8s.core.v1.VolumeArgs(
                name=name,
                persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(  # noqa: TID251 -- `pod` writes what the claim asks of the pod beside it
                    claim_name=mounted.claim.metadata.name,
                    read_only=True if isinstance(mounted, storage.NasClaim) and mounted.read_only else None,
                ),
            )
        case k8s.core.v1.ConfigMap():
            return k8s.core.v1.VolumeArgs(
                name=name, config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=mounted.metadata.name)
            )
        case k8s.core.v1.ConfigMapVolumeSourceArgs():
            return k8s.core.v1.VolumeArgs(name=name, config_map=mounted)
        case k8s.core.v1.SecretVolumeSourceArgs():
            return k8s.core.v1.VolumeArgs(name=name, secret=mounted)
        case k8s.core.v1.EmptyDirVolumeSourceArgs():
            return k8s.core.v1.VolumeArgs(name=name, empty_dir=mounted)
        case k8s.core.v1.EphemeralVolumeSourceArgs():
            return k8s.core.v1.VolumeArgs(name=name, ephemeral=mounted)
