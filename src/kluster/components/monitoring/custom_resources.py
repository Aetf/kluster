"""What kube-state-metrics publishes off custom resources: a row per resource, and the chart values that publish them.

kube-state-metrics reads a custom resource's fields into series by a
configuration of its own, its custom-resource state, which the chart renders
into a ConfigMap and hands to it (`customResourceState`, kube-state-metrics
chart 7.5.3, the stack chart's dependency at 0.91.2). Each resource here is
a `Resource` row, and both halves of what kube-state-metrics needs to publish
it are derived from the row (`values`): the row's configuration, and the
grant to list and watch the resource's objects, without which it publishes
nothing and reports no error a rule reads.

**A change to a row reaches kube-state-metrics after the run, not inside
it.** The run replaces the ConfigMap and leaves the pod template as it was,
since the template carries nothing of the ConfigMap; the kubelet writes the
new content into the pod's volume at its next sync of the pod.
kube-state-metrics watches the file it was given, and on a change it ends
its running collection and starts another on the new content three seconds
later, the process and its container staying (`internal/wrapper.go` and
`pkg/app/server.go` at v2.19.1): a reader that follows its object, which
needs no roll (style/pulumi.md, "Resources and their contents"). Its series
break across that restart as across a restart of its pod; every alert
reads them over a range, a series' last value through `jobs.bridged`
(`rules.inputs` refuses one that reads them at an instant). A configuration
it refuses ends the process, and the container then fails again on each
restart against the same file, so every series of kube-state-metrics stops
and `ScrapeTargetDown` fires for its job, after the run has ended green.

**A database's last base backup is read off its `ObjectStore`**
(`OBJECT_STORE`): the time of the last successful base backup the Barman
Cloud plugin records there for each server name, and the store's creation,
each labelled with the store's namespace, its name and the retention class
the database shape labels it with (`conventions.RETENTION_LABEL`). So a
database is covered by its declaration: the class travels with the store,
and the rule of each class reads every series carrying it
(`rules.BASE_BACKUP_TIME`, `rules.BASE_BACKUP_STORE_CREATED`).

**A volume's last backup is read off its VolSync `ReplicationSource`**
(`REPLICATION_SOURCE`): the time of the source's last successful sync,
`.status.lastSyncTime`, which VolSync sets when a sync succeeds, and the
source's creation, under the same labels as a store's, the class being the
one `claim` labels a backed claim's source with. A source that has never
synced has the second alone, so a source whose syncs never succeed is
reported as one whose syncs stopped (`rules.BACKUP_SYNC_TIME`,
`rules.BACKUP_SOURCE_CREATED`). A source labelled with no class yields
series no class's rule reads.

**A certificate's renewal is read off its cert-manager `Certificate`**
(`CERTIFICATE`): the time cert-manager renews it at, `.status.renewalTime`;
when the certificate in its Secret expires, `.status.notAfter`; and its
`Ready` condition, as its status and the time that status last changed,
each labelled with the certificate's namespace and name. Every `Certificate`
in the cluster is read, whatever program or chart declares it
(`rules.CERTIFICATE_RENEWAL_TIME`, `rules.CERTIFICATE_READY`,
`rules.CERTIFICATE_READY_TRANSITION_TIME`). A certificate never issued has
no renewal time and no expiry, and its condition alone stands for it.

**What has become of a CI runner is read off its `EphemeralRunner`**
(`EPHEMERAL_RUNNER`), the object the controller of the runner scale sets
makes for each: its creation, labelled with its namespace, its name and its
phase (`rules.RUNNER_CREATED`). A runner the controller has given no phase
yet has the series without that label.

The semantics the rows rely on are kube-state-metrics' at v2.19.1, the
release the chart runs (`pkg/customresourcestate/registry_factory.go` and
`config.go`, and `docs/metrics/extend/customresourcestate-metrics.md`): a
`path` that reaches a map yields one series per entry, labelled with the
entry's key under `labelFromKey`, and its value read at `valueFrom` inside
the entry, an entry without that field yielding none; a `path` that reaches
a field yields one series of its value, and one that reaches nothing yields
none; a segment `[key=value]` of a path reaches the first entry of a list whose
`key` holds `value`, so `[type=Ready]` reaches a condition by its type, and a
list holding none reaches nothing (`compilePath`); a `version` of `*` is
every version the kind's definition holds (`ResolveGVKToGVKPs` in
`internal/discovery/discovery.go`); an RFC 3339 string is read
as its Unix time, and a condition's status `True` as 1 and `False` or
`Unknown` as 0 (`toFloat64`); the resource's `labelsFromPath` are read from the
object's root onto every series of it, and a path that reaches nothing adds
no label; and `metricNamePrefix` set empty names each series by its row's
`name` alone, so the names the rules read are spelled once, in `rules`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from kluster import conventions
from kluster.components.monitoring.rules import (
    BACKUP_SOURCE_CREATED,
    BACKUP_SYNC_TIME,
    BASE_BACKUP_STORE_CREATED,
    BASE_BACKUP_TIME,
    CERTIFICATE_READY,
    CERTIFICATE_READY_TRANSITION_TIME,
    CERTIFICATE_RENEWAL_TIME,
    CLASS_LABEL,
    RUNNER_CREATED,
    RUNNER_PHASE_LABEL,
    SERVER_LABEL,
)

__all__ = (
    'CERTIFICATE',
    'CERTIFICATE_NOT_AFTER',
    'EPHEMERAL_RUNNER',
    'OBJECT_STORE',
    'REPLICATION_SOURCE',
    'RESOURCES',
    'Resource',
    'values',
)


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


#: The labels of every series of a backup: the namespace and name of the
#: object it is read off, and the retention class the object is labelled with.
_BACKUP_LABELS: Mapping[str, Sequence[str]] = {
    'namespace': ['metadata', 'namespace'],
    'name': ['metadata', 'name'],
    CLASS_LABEL: ['metadata', 'labels', conventions.RETENTION_LABEL],
}

#: A database's archive, the Barman Cloud plugin's `ObjectStore`, at the
#: version the database shape declares it (`pulumi_crds.barmancloud.v1`).
OBJECT_STORE = Resource(
    group='barmancloud.cnpg.io',
    version='v1',
    kind='ObjectStore',
    plural='objectstores',
    labels=_BACKUP_LABELS,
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

#: A volume's backup, VolSync's `ReplicationSource`, at the version the claim
#: declares it (`pulumi_crds.volsync.v1alpha1`).
REPLICATION_SOURCE = Resource(
    group='volsync.backube',
    version='v1alpha1',
    kind='ReplicationSource',
    plural='replicationsources',
    labels=_BACKUP_LABELS,
    metrics=(
        {
            'name': BACKUP_SYNC_TIME,
            'help': 'The time of the last successful sync of the source, as a Unix time',
            'each': {'type': 'Gauge', 'gauge': {'path': ['status', 'lastSyncTime']}},
        },
        {
            'name': BACKUP_SOURCE_CREATED,
            'help': 'The time the source was created, as a Unix time',
            'each': {'type': 'Gauge', 'gauge': {'path': ['metadata', 'creationTimestamp']}},
        },
    ),
)

#: When the certificate in each cert-manager `Certificate`'s Secret expires,
#: `.status.notAfter`, under the certificate's namespace and name: the
#: deadline a renewal that fails leaves.
CERTIFICATE_NOT_AFTER = 'kube_customresource_certmanager_certificate_not_after_seconds'

#: A certificate's `Ready` condition, the entry of its conditions whose type is
#: `Ready`, which cert-manager keeps on every certificate it has reconciled.
_READY_CONDITION = ('status', 'conditions', '[type=Ready]')

#: A certificate cert-manager issues, its `Certificate`, at the version the
#: certificates component declares it (`pulumi_crds.cert_manager.v1`).
CERTIFICATE = Resource(
    group='cert-manager.io',
    version='v1',
    kind='Certificate',
    plural='certificates',
    labels={'namespace': ['metadata', 'namespace'], 'name': ['metadata', 'name']},
    metrics=(
        {
            'name': CERTIFICATE_RENEWAL_TIME,
            'help': 'The time cert-manager renews the certificate at, as a Unix time',
            'each': {'type': 'Gauge', 'gauge': {'path': ['status', 'renewalTime']}},
        },
        {
            'name': CERTIFICATE_NOT_AFTER,
            'help': 'The time the certificate in the Secret expires, as a Unix time',
            'each': {'type': 'Gauge', 'gauge': {'path': ['status', 'notAfter']}},
        },
        {
            'name': CERTIFICATE_READY,
            'help': "1 where the certificate's Ready condition is True, and 0 where it is False or Unknown",
            'each': {'type': 'Gauge', 'gauge': {'path': [*_READY_CONDITION, 'status']}},
        },
        {
            'name': CERTIFICATE_READY_TRANSITION_TIME,
            'help': "The time the certificate's Ready condition last changed its status, as a Unix time",
            'each': {'type': 'Gauge', 'gauge': {'path': [*_READY_CONDITION, 'lastTransitionTime']}},
        },
    ),
)

#: A runner of a scale set, which the controller makes and no program
#: declares. So it is read at whatever version the controller's chart defines
#: it at: at one written here, a bump of the chart that moved it would end the
#: series, which reads as no runner standing.
EPHEMERAL_RUNNER = Resource(
    group='actions.github.com',
    version='*',
    kind='EphemeralRunner',
    plural='ephemeralrunners',
    labels={
        'namespace': ['metadata', 'namespace'],
        'name': ['metadata', 'name'],
        RUNNER_PHASE_LABEL: ['status', 'phase'],
    },
    metrics=(
        {
            'name': RUNNER_CREATED,
            'help': 'The time the runner was created, as a Unix time',
            'each': {'type': 'Gauge', 'gauge': {'path': ['metadata', 'creationTimestamp']}},
        },
    ),
)

#: Every custom resource kube-state-metrics publishes series off.
RESOURCES: Sequence[Resource] = (OBJECT_STORE, REPLICATION_SOURCE, CERTIFICATE, EPHEMERAL_RUNNER)


def values() -> dict[str, object]:
    """kube-state-metrics' chart values for `RESOURCES`: its custom-resource state, and the grant to read each one.

    The chart adds the grant to list and watch the definitions themselves,
    which kube-state-metrics discovers each resource through, wherever the
    state is enabled (`templates/role.yaml` at kube-state-metrics chart 7.5.3).
    """
    return {
        'customResourceState': {
            'enabled': True,
            'config': {'kind': 'CustomResourceStateMetrics', 'spec': {'resources': [it.config() for it in RESOURCES]}},
        },
        'rbac': {'extraRules': [it.grant() for it in RESOURCES]},
    }
