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

#: The kinds a run reads, by the name `kubectl` takes each by: its plural,
#: and its API group where it has one.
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

#: The core API group as a resource's type spells it, which has no name in
#: Kubernetes.
CORE = 'core'

Object = Mapping[str, object]


class Ref(NamedTuple):
    """One object, by what names it in a cluster."""

    namespace: str
    kind: str
    name: str

    def __str__(self) -> str:
        return f'{self.kind} {self.namespace}/{self.name}'


def kind_of(token: str) -> str:
    """The kind of `KINDS` that a resource of the type `token` declares, or `token` itself where it declares none of them.

    A type is `<package>:<group>/<version>:<kind>`. The group and the kind say
    what the object is. The package says which SDK declares it, and the same
    object can be declared through more than one.
    """
    _, _, declared = token.partition(':')
    versioned, _, kind = declared.partition(':')
    plural, _, group = KINDS.get(kind, '').partition('.')
    return kind if plural and versioned.partition('/')[0] == (group or CORE) else token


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
