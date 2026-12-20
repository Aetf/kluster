"""The Kubernetes objects a run is about: how one is named, and how a field of one is read."""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple, cast

CLAIM = 'PersistentVolumeClaim'
DESTINATION = 'ReplicationDestination'
SOURCE = 'ReplicationSource'
JOB = 'Job'
DATABASE = 'Cluster'
BACKUP = 'Backup'
DEPLOYMENT = 'Deployment'
STATEFUL_SET = 'StatefulSet'
POD = 'Pod'

#: The kinds a run reads, by the name `kubectl` takes each by. The program
#: of `apps` spells a kind the same way, at the end of a resource's type.
KINDS: Mapping[str, str] = {
    CLAIM: 'persistentvolumeclaims',
    DESTINATION: 'replicationdestinations.volsync.backube',
    SOURCE: 'replicationsources.volsync.backube',
    JOB: 'jobs.batch',
    DATABASE: 'clusters.postgresql.cnpg.io',
    BACKUP: 'backups.postgresql.cnpg.io',
    DEPLOYMENT: 'deployments.apps',
    STATEFUL_SET: 'statefulsets.apps',
    POD: 'pods',
}

#: The kinds that run an application at a count.
WORKLOADS = (DEPLOYMENT, STATEFUL_SET)

Object = Mapping[str, object]


class Ref(NamedTuple):
    """One object, by what names it in a cluster."""

    namespace: str
    kind: str
    name: str

    def __str__(self) -> str:
        return f'{self.kind} {self.namespace}/{self.name}'


def at(value: object, *path: str) -> object:
    """What `value` holds under `path`, or None where a step of it is not there."""
    for step in path:
        if not isinstance(value, Mapping):
            return None
        value = cast('Object', value).get(step)
    return value


def items(value: object, *path: str) -> list[object]:
    """The list `value` holds under `path`, empty where there is none."""
    found = at(value, *path)
    return cast('list[object]', found) if isinstance(found, list) else []


def owners(value: object) -> dict[str, str]:
    """The kind of each owner the object `value` names, by the owner's uid."""
    return {str(at(it, 'uid')): str(at(it, 'kind')) for it in items(value, 'metadata', 'ownerReferences')}
