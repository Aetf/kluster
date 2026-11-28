"""What kube-state-metrics publishes off custom resources: the series the backup-freshness family reads of a database.

kube-state-metrics reads a custom resource's fields into series by a
configuration of its own, its custom-resource state, which the chart renders
into a ConfigMap and hands to it (`customResourceState`, kube-state-metrics
chart 7.5.3, the stack chart's dependency at 0.91.2). Each resource here is
a `Resource` row, and both halves of what kube-state-metrics needs to publish
it are derived from the row (`values`): the row's configuration, and the
grant to list and watch the resource's objects, without which it publishes
nothing and reports no error a rule reads.

**A database's last base backup is read off its `ObjectStore`**
(`OBJECT_STORE`): the time of the last successful base backup the Barman
Cloud plugin records there for each server name, and the store's creation,
each labelled with the store's namespace, its name and the retention class
the database shape labels it with (`conventions.RETENTION_LABEL`). So a
database is covered by its declaration: the class travels with the store,
and the rule of each class reads every series carrying it
(`rules.BASE_BACKUP_TIME`, `rules.BASE_BACKUP_STORE_CREATED`).

The semantics the rows rely on are kube-state-metrics' at v2.19.1, the
release the chart runs (`pkg/customresourcestate/registry_factory.go` and
`config.go`, and `docs/metrics/extend/customresourcestate-metrics.md`): a
`path` that reaches a map yields one series per entry, labelled with the
entry's key under `labelFromKey`, and its value read at `valueFrom` inside
the entry, an entry without that field yielding none; an RFC 3339 string is
read as its Unix time; the resource's `labelsFromPath` are read from the
object's root onto every series of it, and a path that reaches nothing adds
no label; and `metricNamePrefix` set empty names each series by its row's
`name` alone, so the names the rules read are spelled once, in `rules`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from kluster.components.monitoring.rules import (
    BASE_BACKUP_STORE_CREATED,
    BASE_BACKUP_TIME,
    CLASS_LABEL,
    SERVER_LABEL,
)
from kluster.conventions.cluster import RETENTION_LABEL

__all__ = ('OBJECT_STORE', 'RESOURCES', 'Resource', 'values')


@dataclass(frozen=True, kw_only=True)
class Resource:
    """One custom resource kube-state-metrics publishes series off: its kind, and the series' configuration."""

    group: str
    version: str
    kind: str
    plural: str
    """The resource's name in the API, which the grant names."""
    labels: Mapping[str, Sequence[str]]
    """Each label every series of the resource carries, and the path in the object it is read from."""
    metrics: Sequence[Mapping[str, object]]
    """kube-state-metrics' `metrics` of the resource, each named in full."""

    def config(self) -> dict[str, object]:
        """The resource as kube-state-metrics' configuration spells it."""
        return {
            'groupVersionKind': {'group': self.group, 'version': self.version, 'kind': self.kind},
            'metricNamePrefix': '',
            'labelsFromPath': {name: list(path) for name, path in self.labels.items()},
            'metrics': [dict(metric) for metric in self.metrics],
        }

    def grant(self) -> dict[str, list[str]]:
        """The rule of kube-state-metrics' role that lets it read the resource's objects in every namespace."""
        return {'apiGroups': [self.group], 'resources': [self.plural], 'verbs': ['list', 'watch']}


#: A database's archive, the Barman Cloud plugin's `ObjectStore`, at the
#: version the database shape declares it (`pulumi_crds.barmancloud.v1`).
OBJECT_STORE = Resource(
    group='barmancloud.cnpg.io',
    version='v1',
    kind='ObjectStore',
    plural='objectstores',
    labels={
        'namespace': ['metadata', 'namespace'],
        'name': ['metadata', 'name'],
        CLASS_LABEL: ['metadata', 'labels', RETENTION_LABEL],
    },
    metrics=(
        {
            'name': BASE_BACKUP_TIME,
            'help': 'The time of the last successful base backup of each server name in the store, as a Unix time',
            'each': {
                'type': 'Gauge',
                'gauge': {
                    'path': ['status', 'serverRecoveryWindow'],
                    'labelFromKey': SERVER_LABEL,
                    'valueFrom': ['lastSuccessfulBackupTime'],
                },
            },
        },
        {
            'name': BASE_BACKUP_STORE_CREATED,
            'help': 'The time the store was created, as a Unix time',
            'each': {'type': 'Gauge', 'gauge': {'path': ['metadata', 'creationTimestamp']}},
        },
    ),
)

#: Every custom resource kube-state-metrics publishes series off.
RESOURCES: Sequence[Resource] = (OBJECT_STORE,)


def values(resources: Sequence[Resource] = RESOURCES) -> dict[str, object]:
    """kube-state-metrics' chart values for `resources`: its custom-resource state, and the grant to read each one.

    The chart adds the grant to list and watch the definitions themselves,
    which kube-state-metrics discovers each resource through, wherever the
    state is enabled (`templates/role.yaml` at kube-state-metrics chart 7.5.3).
    """
    return {
        'customResourceState': {
            'enabled': True,
            'config': {'kind': 'CustomResourceStateMetrics', 'spec': {'resources': [it.config() for it in resources]}},
        },
        'rbac': {'extraRules': [it.grant() for it in resources]},
    }
