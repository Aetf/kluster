"""The application base's database, declared against mocks, its restore drill run under its image's `python3`, and the drill's admission judged by the cluster's API server.

Every database here is the test's own, each in a namespace of its own beside
an application namespace that declares the database's API clients, so what is
held is how a database's arguments decide what is emitted. The retention
class is the test's own too, with a schedule and counts no class of
`conventions` carries.

Literals written here are the upstream projects' contracts: CloudNativePG's
and the Barman Cloud plugin's fields, the definition's six-field schedule,
Cilium's policy fields, the operator's name for a cluster's first pod,
`kubectl`'s and `psql`'s command lines, which the fake `kubectl` answers, and
the API server's flags, a service account's user name and the words the
server refuses a request in.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
import shlex
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import control_plane
import pinned_image
import process_sessions
import pytest
import pytest_asyncio
import yaml
from control_plane import ADMIN, CASE_TIMEOUT, CONTROL_PLANE_PINS, ApiServer, typed, until
from mock_monitor import AUTONAME_SUFFIX, Autonaming, Recorder, declaring, run_with
from node_selection import ARCHITECTURE_LABEL, NODES, matches, schedulable
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT
from talos_images import default_images

from kluster import conventions
from kluster.components.apps.database import (
    API_CLIENTS,
    DATABASE_LABEL,
    DRILL_ADMISSION_LABEL,
    DRILL_POLICY,
    Drill,
    Empty,
    LegacyStore,
    OwnArchive,
    database,
    drill_admission,
    drill_job,
    recovery_window,
)
from kluster.components.monitoring.operator_objects import type_token
from kluster.lib.k8s import UNCONSTRAINED, Ciphertext, Cpu, Estimate, Memory, Resources, application_namespace, at_home
from kluster.lib.versions import ImagePin

CLUSTER = 'crds:postgresql.cnpg.io/v1:Cluster'
SCHEDULED_BACKUP = 'crds:postgresql.cnpg.io/v1:ScheduledBackup'
OBJECT_STORE = 'crds:barmancloud.cnpg.io/v1:ObjectStore'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
CRONJOB = 'kubernetes:batch/v1:CronJob'
CONFIGMAP = 'kubernetes:core/v1:ConfigMap'
ROLE = 'kubernetes:rbac.authorization.k8s.io/v1:Role'
ROLE_BINDING = 'kubernetes:rbac.authorization.k8s.io/v1:RoleBinding'
CLUSTER_ROLE = 'kubernetes:rbac.authorization.k8s.io/v1:ClusterRole'
CLUSTER_ROLE_BINDING = 'kubernetes:rbac.authorization.k8s.io/v1:ClusterRoleBinding'
VMRULE = type_token('VMRule')


#: A class of the test's own, unlike any of `conventions`.
WEEKDAY = conventions.RetentionClass(
    name='weekday', schedule='17 5 * * 2', period=dt.timedelta(weeks=1), daily=9, monthly=2
)

OPERAND = ImagePin('registry.example.invalid/postgres', '17.9', f'sha256:{"a" * 64}')
#: The pin the drill's image is configured from, whose `python3` runs its script.
DRILL_PIN = 'database-restore-drill'
DRILL_IMAGE = pinned_image.pinned(DRILL_PIN)

RESOURCES = Resources(Memory(request=256, limit=512), Cpu(request=100, limit=1000), Estimate("a test's figures"))
#: The application's constraints, which its database is handed.
CONSTRAINTS = at_home('mounts something only the home site reaches')

#: The legacy store a migrated database recovers from, as the land hands it.
LEGACY = LegacyStore(
    destination_path='gs://legacy-photos-backup',
    server_name='photos-db-1a2b3c',
    key='gcs_credentials',
    ciphertext='AgB-ported-photos',
)


def writer_key_data(namespace: str) -> dict[str, str]:
    """The ciphertext a namespace's writer key holds, naming the namespace."""
    return {'AWS_ACCESS_KEY_ID': f'{namespace}-id', 'AWS_SECRET_ACCESS_KEY': f'{namespace}-secret'}


def writer_key(namespace: str) -> Ciphertext:
    """A namespace's sealed writer key of the barman family (`writer_key_data`)."""
    return Ciphertext(
        conventions.sealed.writer_key(namespace, conventions.BackupFamily.BARMAN), writer_key_data(namespace)
    )


def declare(name: str, namespace: str, cluster: str | None = None, **overrides: Any) -> None:
    """A database of the test's own, named `cluster` or after its namespace, beside the namespace, which declares its API clients."""
    _ = application_namespace(f'{name}-namespace', name=namespace, api_clients=API_CLIENTS)
    arguments: dict[str, Any] = {
        'namespace': namespace,
        'image': OPERAND,
        'dbname': 'app',
        'origin': Empty(),
        'architecture': 'amd64',
        'resources': RESOURCES,
        'constraints': CONSTRAINTS,
        'writer_key': writer_key(namespace),
        'drill': Drill(table='Expense', extensions=('pg_cron', 'cube')),
        'drill_image': DRILL_IMAGE,
        **overrides,
    }
    _ = database(name, cluster or namespace, 3, WEEKDAY, **arguments)


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """An empty database, a migrated one, one of its own archive, a free one, two in one namespace, and the drills' policy."""
    monitor = await run_with(Autonaming(), stack='apps')
    async with declaring():
        declare(
            'ledger',
            'ledger',
            shared_preload_libraries=('pg_cron',),
            parameters={'cron.database_name': 'app'},
            origin=Empty(application_sql=('CREATE EXTENSION pg_cron;',)),
        )
        declare('photos', 'photos', origin=LEGACY)
        declare('standing', 'standing', origin=OwnArchive())
        declare('free', 'free', constraints=UNCONSTRAINED, architecture='arm64')
        declare('pair-a', 'pair', 'alpha')
        declare('pair-b', 'pair', 'beta')
        _ = drill_admission('drill-admission')
    return monitor


def of(monitor: Recorder, typ: str, namespace: str) -> list[dict[str, Any]]:
    return [it.inputs for it in monitor.of_type(typ) if it.inputs['metadata'].get('namespace') == namespace]


def one(monitor: Recorder, typ: str, namespace: str) -> dict[str, Any]:
    (found,) = of(monitor, typ, namespace)
    return found


def named(monitor: Recorder, typ: str, namespace: str, name: str) -> dict[str, Any]:
    (found,) = (it for it in of(monitor, typ, namespace) if it['metadata']['name'] == name)
    return found


def archiver(cluster: dict[str, Any]) -> dict[str, str]:
    """The parameters of the cluster's one WAL archiver."""
    (plugin,) = (it for it in cluster['spec'].get('plugins', []) if it.get('isWALArchiver'))
    return plugin['parameters']


def archive_path(monitor: Recorder, namespace: str, parameters: Mapping[str, str]) -> str:
    """Where a plugin's parameters point: its store's destination, and the server name under it."""
    store = named(monitor, OBJECT_STORE, namespace, parameters['barmanObjectName'])
    return f'{store["spec"]["configuration"]["destinationPath"]}/{parameters["serverName"]}'


def drill_files(monitor: Recorder, cronjob: dict[str, Any]) -> dict[str, str]:
    """The drill's script and manifest, off the ConfigMap under a generated name that its pod mounts."""
    (mounted,) = (it['configMap']['name'] for it in drill_pod(cronjob)['spec']['volumes'] if 'configMap' in it)
    (files,) = (
        it.inputs
        for it in monitor.of_type(CONFIGMAP)
        if 'name' not in it.inputs['metadata'] and f'{it.name}-{AUTONAME_SUFFIX}' == mounted
    )
    assert files['metadata']['namespace'] == cronjob['metadata']['namespace']
    return files['data']


def drill_manifest(monitor: Recorder, namespace: str, database: str | None = None) -> dict[str, Any]:
    """The cluster the drill of the namespace's one database recovers, or of `database` where the namespace holds two."""
    cronjob = drill_cronjob(monitor, namespace, database)
    files = drill_files(monitor, cronjob)
    container = drill_container(cronjob)
    manifest = environment(container)['MANIFEST']
    (mount,) = (it for it in container['volumeMounts'] if manifest.startswith(f'{it["mountPath"]}/'))
    return json.loads(files[manifest.removeprefix(f'{mount["mountPath"]}/')])


def drill_cronjob(monitor: Recorder, namespace: str, database: str | None = None) -> dict[str, Any]:
    if database is None:
        return one(monitor, CRONJOB, namespace)
    return named(monitor, CRONJOB, namespace, drill_job(namespace, database).cronjob)


def drill_pod(cronjob: dict[str, Any]) -> dict[str, Any]:
    return cronjob['spec']['jobTemplate']['spec']['template']


def drill_container(cronjob: dict[str, Any]) -> dict[str, Any]:
    (container,) = drill_pod(cronjob)['spec']['containers']
    return container


def environment(container: dict[str, Any]) -> dict[str, str]:
    return {it['name']: it['value'] for it in container['env']}


# -- The archive -----------------------------------------------------------------------


@pytest.mark.parametrize('database', ['alpha', 'beta'])
def test_the_archive_is_the_namespaces_barman_path_of_the_databases_name(declared: Recorder, database: str) -> None:
    """The archiver writes under the `Cluster`'s name, and the drill reads there: the `repo_path` of the namespace and that name."""
    cluster = named(declared, CLUSTER, 'pair', database)
    (source,) = drill_manifest(declared, 'pair', database)['spec']['externalClusters']

    assert archive_path(declared, 'pair', archiver(cluster)) == (
        f's3://{conventions.BackupFamily.BARMAN.bucket}/{conventions.repo_path(conventions.BackupFamily.BARMAN, "pair", database)}'
    )
    assert source['plugin']['parameters'] == archiver(cluster)


def test_the_archive_is_written_with_the_namespaces_writer_key_at_the_buckets_endpoint(declared: Recorder) -> None:
    """The store reads both halves of the writer key, and the region, from the one Secret the key is sealed into."""
    store = one(declared, OBJECT_STORE, 'ledger')
    configuration = store['spec']['configuration']
    credentials = configuration['s3Credentials']
    secret = named(declared, SEALED_SECRET, 'ledger', credentials['accessKeyId']['name'])

    assert configuration['endpointURL'].endswith('.backblazeb2.com')
    assert {credentials[it]['name'] for it in ('accessKeyId', 'secretAccessKey', 'region')} == {
        secret['metadata']['name']
    }
    assert secret['spec']['encryptedData'] == writer_key_data('ledger')
    assert {credentials['accessKeyId']['key'], credentials['secretAccessKey']['key']} == set(writer_key_data('ledger'))
    assert secret['spec']['template']['data'][credentials['region']['key']] == conventions.B2_ACCOUNT.region
    assert secret['metadata']['annotations'] == {'sealedsecrets.bitnami.com/namespace-wide': 'true'}


def test_base_backups_are_scheduled_and_kept_by_the_retention_class(declared: Recorder) -> None:
    """The class's cron line with the definition's seconds field ahead of it, and barman's window as deep as the class."""
    backup = one(declared, SCHEDULED_BACKUP, 'ledger')
    cluster = one(declared, CLUSTER, 'ledger')
    store = one(declared, OBJECT_STORE, 'ledger')
    seconds, *fields = backup['spec']['schedule'].split()

    assert seconds == '0'
    assert ' '.join(fields) == WEEKDAY.schedule
    assert backup['metadata']['labels'][conventions.RETENTION_LABEL] == WEEKDAY.name
    assert backup['spec']['cluster']['name'] == cluster['metadata']['name']
    assert backup['spec']['method'] == 'plugin'
    assert backup['spec']['immediate'] is True
    assert store['spec']['retentionPolicy'] == recovery_window(WEEKDAY)


@pytest.mark.parametrize(
    ('retention', 'window'),
    [
        (
            conventions.RetentionClass(
                name='a', schedule='0 3 * * *', period=dt.timedelta(days=1), daily=30, monthly=12
            ),
            '12m',
        ),
        (conventions.RetentionClass(name='b', schedule='0 4 * * 0', period=dt.timedelta(weeks=1), weekly=4), '4w'),
        (conventions.RetentionClass(name='c', schedule='0 3 * * *', period=dt.timedelta(days=1), daily=30), '30d'),
    ],
)
def test_the_window_reaches_as_far_back_as_the_deepest_tier(retention: conventions.RetentionClass, window: str) -> None:
    """barman thins nothing inside its window, so the window is the class's reach, in its deepest tier's unit."""
    assert recovery_window(retention) == window


def test_a_class_that_keeps_nothing_has_no_window() -> None:
    with pytest.raises(ValueError, match='keeps nothing'):
        _ = recovery_window(conventions.RetentionClass(name='none', schedule='0 3 * * *', period=dt.timedelta(days=1)))


# -- The bootstrap ----------------------------------------------------------------------


def test_a_migrated_database_recovers_from_the_store_it_is_handed_and_archives_to_the_bucket(
    declared: Recorder,
) -> None:
    """The legacy store is read once, through its ported credential, and nothing is written back to it."""
    cluster = one(declared, CLUSTER, 'photos')
    recovery = cluster['spec']['bootstrap']['recovery']
    (source,) = (it for it in cluster['spec']['externalClusters'] if it['name'] == recovery['source'])
    legacy = named(declared, OBJECT_STORE, 'photos', source['plugin']['parameters']['barmanObjectName'])
    credential = legacy['spec']['configuration']['googleCredentials']['applicationCredentials']
    sealed = named(declared, SEALED_SECRET, 'photos', credential['name'])
    written = archive_path(declared, 'photos', archiver(cluster))

    assert 'initdb' not in cluster['spec']['bootstrap']
    assert legacy['spec']['configuration']['destinationPath'] == LEGACY.destination_path
    assert source['plugin']['parameters']['serverName'] == LEGACY.server_name
    assert sealed['spec']['encryptedData'] == {LEGACY.key: LEGACY.ciphertext}
    assert credential['key'] == LEGACY.key
    assert recovery['database'] == recovery['owner'] == 'app'
    assert written.startswith(
        f's3://{conventions.BackupFamily.BARMAN.bucket}/{conventions.repo_path(conventions.BackupFamily.BARMAN, "photos")}'
    )
    assert not written.startswith(LEGACY.destination_path)


def test_a_database_that_migrates_nothing_is_initialized_with_its_sql(declared: Recorder) -> None:
    cluster = one(declared, CLUSTER, 'ledger')
    initdb = cluster['spec']['bootstrap']['initdb']

    assert 'externalClusters' not in cluster['spec']
    assert initdb['database'] == initdb['owner'] == 'app'
    assert initdb['postInitApplicationSQL'] == ['CREATE EXTENSION pg_cron;']
    assert of(declared, OBJECT_STORE, 'ledger') == [one(declared, OBJECT_STORE, 'ledger')]


#: The annotation under which barman archives into a path that lists an
#: archive, and the value that sets it (CloudNativePG's
#: `docs/src/labels_annotations.md`, at v1.30.0).
SKIP_EMPTY_ARCHIVE_CHECK = ('cnpg.io/skipEmptyWalArchiveCheck', 'enabled')


def skips_the_check(cluster: dict[str, Any]) -> bool:
    return SKIP_EMPTY_ARCHIVE_CHECK in cluster['metadata'].get('annotations', {}).items()


def test_a_database_of_its_own_archive_recovers_from_where_it_archives_and_skips_the_check(declared: Recorder) -> None:
    """Another store or server name is another history, and with the check the database recovers none: its archive is not empty."""
    cluster = one(declared, CLUSTER, 'standing')
    recovery = cluster['spec']['bootstrap']['recovery']
    (source,) = (it for it in cluster['spec']['externalClusters'] if it['name'] == recovery['source'])

    assert 'initdb' not in cluster['spec']['bootstrap']
    assert source['plugin'] == {
        'name': archiver_plugin(cluster['spec'])['name'],
        'parameters': archiver(cluster),
    }
    assert recovery['database'] == recovery['owner'] == 'app'
    assert skips_the_check(cluster)


@pytest.mark.parametrize('namespace', ['ledger', 'photos'])
def test_a_database_that_lands_keeps_the_check_for_an_empty_archive(declared: Recorder, namespace: str) -> None:
    """An archive already at its path is another database's, which a land would write its own history into."""
    assert not skips_the_check(one(declared, CLUSTER, namespace))


def instance_pod(spec: Mapping[str, Any]) -> dict[str, Any]:
    """What the operator puts on an instance's pod from a `Cluster`'s spec: its node affinity, tolerations and priority."""
    affinity = spec.get('affinity', {})
    return {
        **({'affinity': {'nodeAffinity': affinity['nodeAffinity']}} if 'nodeAffinity' in affinity else {}),
        **({'tolerations': affinity['tolerations']} if 'tolerations' in affinity else {}),
        **({'priorityClassName': spec['priorityClassName']} if 'priorityClassName' in spec else {}),
    }


def test_a_database_runs_one_instance_where_its_application_may_with_its_resources(declared: Recorder) -> None:
    spec = one(declared, CLUSTER, 'ledger')['spec']

    assert declared.options_of('ledger', CLUSTER).protect is True
    assert spec['instances'] == 1
    assert schedulable(instance_pod(spec)) == schedulable(CONSTRAINTS.pod_fields_json())
    assert spec['resources'] == RESOURCES.rendered()
    assert spec['imageName'] == str(OPERAND)
    assert spec['storage']['size'] == '3Gi'
    assert spec['postgresql'] == {'shared_preload_libraries': ['pg_cron'], 'parameters': {'cron.database_name': 'app'}}


@pytest.mark.parametrize('namespace', ['ledger', 'free'])
def test_an_instance_is_held_where_its_claim_keeps_it(declared: Recorder, namespace: str) -> None:
    """Its claim keeps it to its node, so it outranks free pods, whatever its application's constraints."""
    assert (
        instance_pod(one(declared, CLUSTER, namespace)['spec'])['priorityClassName'] == conventions.HELD_PRIORITY_CLASS
    )


def test_an_instance_held_at_home_stays_through_an_outage_of_the_uplink(declared: Recorder) -> None:
    pod = instance_pod(one(declared, CLUSTER, 'ledger')['spec'])

    assert pod['tolerations'] == CONSTRAINTS.pod_fields_json()['tolerations']


@pytest.mark.parametrize(('namespace', 'architecture'), [('ledger', 'amd64'), ('free', 'arm64')])
def test_the_instance_and_the_drills_recovered_one_run_on_the_databases_architecture_alone(
    declared: Recorder, namespace: str, architecture: str
) -> None:
    """PostgreSQL reads a data directory or an archive on the architecture it was written on alone, and a claim of `local` binds on any node."""
    application = CONSTRAINTS if namespace == 'ledger' else UNCONSTRAINED
    admitted = {
        node for node in schedulable(application.pod_fields_json()) if NODES[node][ARCHITECTURE_LABEL] == architecture
    }

    assert admitted
    for spec in (one(declared, CLUSTER, namespace)['spec'], drill_manifest(declared, namespace)['spec']):
        assert schedulable(instance_pod(spec)) == admitted


def test_an_instance_writes_in_the_class_that_caps_the_disk_etcd_shares(declared: Recorder) -> None:
    """The operator copies `inheritedMetadata` onto the instance's pod, and onto the drill's recovered instance's."""

    def annotations(spec: Mapping[str, Any]) -> dict[str, str]:
        return spec['inheritedMetadata'].get('annotations') or {}

    assert annotations(one(declared, CLUSTER, 'ledger')['spec']) == dict(conventions.ETCD_DISK_WRITER.pod_annotation)
    assert annotations(drill_manifest(declared, 'ledger')['spec']) == dict(conventions.ETCD_DISK_WRITER.pod_annotation)


def test_the_drills_pod_states_its_applications_constraints_and_no_hold(declared: Recorder) -> None:
    """It mounts no claim, so it is held only where its application is."""
    spec = drill_pod(one(declared, CRONJOB, 'ledger'))['spec']

    assert schedulable(spec) == schedulable(CONSTRAINTS.pod_fields_json())
    assert spec['tolerations'] == CONSTRAINTS.pod_fields_json()['tolerations']


@pytest.mark.parametrize('namespace', ['ledger', 'photos'])
def test_a_database_and_its_drill_hold_one_instance_with_no_disruption_budget(
    declared: Recorder, namespace: str
) -> None:
    """A budget over one instance refuses every eviction of it, so a drain of its node would hang (operations.md §3)."""
    for spec in (one(declared, CLUSTER, namespace)['spec'], drill_manifest(declared, namespace)['spec']):
        assert spec['instances'] == 1
        assert spec['enablePDB'] is False


@pytest.mark.parametrize('namespace', ['ledger', 'photos'])
def test_every_store_holds_the_plugins_sidecar_to_a_cpu_limit(declared: Recorder, namespace: str) -> None:
    """The sidecar runs in every instance and every recovery, on a cloud node beside etcd too."""
    stores = of(declared, OBJECT_STORE, namespace)

    assert stores
    for store in stores:
        resources = store['spec']['instanceSidecarConfiguration']['resources']
        assert resources['limits']['cpu'], store['metadata']['name']


# -- The pods and the API ---------------------------------------------------------------


def _api_denied(monitor: Recorder, namespace: str, labels: Mapping[str, str]) -> bool:
    """Whether the namespace's egress block denies a pod carrying `labels` the API's port on a node.

    The block names a label with its source, which for a pod's is `k8s`.
    """
    sourced = {f'k8s:{key}': value for key, value in labels.items()}
    port = str(conventions.MANAGEMENT_PORTS.kubernetes)
    block = named(monitor, POLICY, namespace, 'egress-block')
    for spec in block['specs']:
        for deny in spec.get('egressDeny', []):
            ports = [it['port'] for rule in deny.get('toPorts', []) for it in rule['ports']]
            if deny.get('toEntities') and ports == [port] and matches(spec['endpointSelector'], sourced):
                return True
    return False


@pytest.mark.parametrize('namespace', ['ledger', 'photos'])
def test_the_instances_and_the_drills_pods_reach_the_api_in_a_namespace_declaring_its_clients(
    declared: Recorder, namespace: str
) -> None:
    """Each pod that calls the API carries the label the namespace's declaration lets through, and only that opens it."""
    instances = one(declared, CLUSTER, namespace)['spec']['inheritedMetadata']['labels']
    recovered = drill_manifest(declared, namespace)['spec']['inheritedMetadata']['labels']
    drill = drill_pod(one(declared, CRONJOB, namespace))['metadata']['labels']

    assert _api_denied(declared, namespace, {})
    for labels in (instances, recovered, drill):
        assert not _api_denied(declared, namespace, labels), labels


@pytest.mark.parametrize('namespace', ['ledger', 'photos'])
def test_the_operator_reaches_every_instance_on_the_status_port_alone(declared: Recorder, namespace: str) -> None:
    """The namespace's default-deny admits no other namespace, and the operator reads each instance's status."""
    instances = one(declared, CLUSTER, namespace)['spec']['inheritedMetadata']['labels']
    recovered = drill_manifest(declared, namespace)['spec']['inheritedMetadata']['labels']
    drill = drill_pod(one(declared, CRONJOB, namespace))['metadata']['labels']
    (reach,) = (
        it
        for it in of(declared, POLICY, namespace)
        if 'ingress' in it.get('spec', {}) and it['metadata']['name'] != 'default-deny'
    )
    spec = reach['spec']
    (rule,) = spec['ingress']
    (peer,) = rule['fromEndpoints']

    assert matches(spec['endpointSelector'], instances)
    assert matches(spec['endpointSelector'], recovered)
    assert not matches(spec['endpointSelector'], drill)
    assert peer == {'matchLabels': {'io.kubernetes.pod.namespace': conventions.CNPG_NAMESPACE}}
    assert rule['toPorts'] == [{'ports': [{'port': '8000', 'protocol': 'TCP'}]}]


# -- The drill ---------------------------------------------------------------------------


@pytest.mark.parametrize('namespace', ['ledger', 'photos', 'standing'])
def test_the_drill_recovers_the_databases_instance_from_its_archive_and_archives_nowhere(
    declared: Recorder, namespace: str
) -> None:
    """A recovered cluster archiving under the database's server name would write over the database's archive."""
    cluster = one(declared, CLUSTER, namespace)['spec']
    manifest = drill_manifest(declared, namespace)
    recovered = manifest['spec']
    (source,) = (
        it for it in recovered['externalClusters'] if it['name'] == recovered['bootstrap']['recovery']['source']
    )

    assert manifest['metadata']['namespace'] == namespace
    assert recovered['bootstrap']['recovery']['database'] == recovered['bootstrap']['recovery']['owner'] == 'app'
    assert manifest['metadata']['name'] != one(declared, CLUSTER, namespace)['metadata']['name']
    assert 'plugins' not in recovered and 'backup' not in recovered
    assert source['plugin'] == {
        'name': archiver_plugin(cluster)['name'],
        'parameters': archiver(one(declared, CLUSTER, namespace)),
    }
    for field in ('imageName', 'affinity', 'resources', 'postgresql', 'storage'):
        assert recovered.get(field) == cluster.get(field), field


def archiver_plugin(spec: dict[str, Any]) -> dict[str, Any]:
    (plugin,) = (it for it in spec['plugins'] if it.get('isWALArchiver'))
    return plugin


#: The verbs that change an object or run in it, which the drill's role holds on its own objects alone.
MUTATING = frozenset({'patch', 'update', 'delete', 'deletecollection'})


def test_the_drills_role_reaches_its_own_cluster_and_pod_in_its_namespace_alone(declared: Recorder) -> None:
    """A Role in the database's namespace, bound to the drill's account, whose every change or exec names the drill's.

    A poisoned drill image runs with this token, so a verb that changes or
    enters an object reaches the throwaway cluster and its one pod, which
    the operator names `<cluster>-1`, and nothing else in the namespace;
    `create` names nothing, since the object does not exist yet.
    """
    cronjob = one(declared, CRONJOB, 'ledger')
    account = drill_pod(cronjob)['spec']['serviceAccountName']
    role = one(declared, ROLE, 'ledger')
    binding = one(declared, ROLE_BINDING, 'ledger')
    drill = drill_manifest(declared, 'ledger')['metadata']['name']
    own = {('postgresql.cnpg.io', 'clusters'): [drill], ('', 'pods/exec'): [f'{drill}-1']}

    assert declared.of_type(CLUSTER_ROLE) == []
    assert declared.of_type(CLUSTER_ROLE_BINDING) == []
    assert binding['roleRef'] == {
        'apiGroup': 'rbac.authorization.k8s.io',
        'kind': 'Role',
        'name': role['metadata']['name'],
    }
    assert binding['subjects'] == [{'kind': 'ServiceAccount', 'name': account, 'namespace': 'ledger'}]
    for rule in role['rules']:
        (group,), (kind,) = rule['apiGroups'], rule['resources']
        verbs = set(rule['verbs'])
        assert kind in {'clusters', 'pods', 'pods/exec'}, kind
        if verbs & MUTATING or kind == 'pods/exec':
            assert rule.get('resourceNames') == own[group, kind], rule
    assert any(rule['resources'] == ['pods/exec'] for rule in role['rules'])
    assert any('delete' in rule['verbs'] for rule in role['rules'])


def _threshold(expr: str) -> dt.timedelta:
    """The age a stale alert fires past, in the duration syntax its expression ends in."""
    found = re.search(r'> (\d+)([wdhms])$', expr)
    assert found is not None, expr
    unit = {'w': 'weeks', 'd': 'days', 'h': 'hours', 'm': 'minutes', 's': 'seconds'}[found[2]]
    return dt.timedelta(**{unit: int(found[1])})


@pytest.mark.parametrize('namespace', ['ledger', 'photos'])
def test_the_drills_rules_watch_the_cronjob_declared_beside_them(declared: Recorder, namespace: str) -> None:
    """A drill that stops running or fails raises an alert, held to the CronJob declared beside it.

    Each rule's tier, summary and playbook are held by the monitoring suite's
    gate over every rule the programs declare, this one among them
    (`tests/test_monitoring.py`, a database wired beside `apps`).
    """
    cronjob = one(declared, CRONJOB, namespace)
    spec = cronjob['spec']['jobTemplate']['spec']
    (group,) = one(declared, VMRULE, namespace)['spec']['groups']
    selector = f'{{namespace="{namespace}", cronjob="{cronjob["metadata"]["name"]}"}}'
    rules = {rule['alert']: rule for rule in group['rules']}
    (stale,) = (rule for name, rule in rules.items() if name.endswith('Stale'))
    (failed,) = (rule for name, rule in rules.items() if name.endswith('Failed'))

    assert len(rules) == 2
    assert failed['for'] == conventions.duration(dt.timedelta(seconds=spec['activeDeadlineSeconds']))
    # A run on one day of every month succeeds inside the threshold whatever
    # the month's length: 31 days is the longest gap between two runs of a
    # cron line that names a day every month has.
    assert _threshold(stale['expr']) > dt.timedelta(days=31) + dt.timedelta(seconds=spec['activeDeadlineSeconds'])
    for rule in (stale, failed):
        assert selector in rule['expr'], rule['expr']


@pytest.mark.parametrize('namespace', ['ledger', 'photos'])
def test_the_drill_runs_as_its_job_of_the_scheduled_job_family(declared: Recorder, namespace: str) -> None:
    """The job the family's rules read is the CronJob declared: its name, its deadline, its starting deadline."""
    row = drill_job(namespace, one(declared, CLUSTER, namespace)['metadata']['name'])
    cronjob = one(declared, CRONJOB, namespace)
    spec = cronjob['spec']
    minute, hour, day, month, weekday = spec['schedule'].split()
    ready = int(environment(drill_container(cronjob))['READY_TIMEOUT'])
    assert row.starting_deadline is not None

    assert cronjob['metadata']['name'] == row.cronjob
    assert spec['jobTemplate']['spec']['activeDeadlineSeconds'] == row.deadline.total_seconds()
    assert spec['startingDeadlineSeconds'] == row.starting_deadline.total_seconds()
    assert (month, weekday) == ('*', '*')
    assert all(field.isdigit() for field in (minute, hour, day))
    # A day every month has, so the drill runs every month: one past the 28th
    # skips the months without it, a gap past the stale threshold.
    assert 1 <= int(day) <= 28, day
    assert spec['concurrencyPolicy'] == 'Forbid'
    assert spec['jobTemplate']['spec']['backoffLimit'] == 0
    assert 0 < ready < row.deadline.total_seconds()


def test_the_drills_pod_runs_restricted_with_its_resources_bounded(declared: Recorder) -> None:
    pod = drill_pod(one(declared, CRONJOB, 'ledger'))['spec']
    container = drill_container(one(declared, CRONJOB, 'ledger'))

    assert pod['securityContext']['runAsNonRoot'] is True
    assert pod['securityContext']['runAsUser'] != 0
    assert pod['securityContext']['seccompProfile'] == {'type': 'RuntimeDefault'}
    assert container['securityContext']['allowPrivilegeEscalation'] is False
    assert container['securityContext']['capabilities'] == {'drop': ['ALL']}
    assert set(container['resources']['limits']) == {'cpu', 'memory'}


# -- Refusals --------------------------------------------------------------------------


def _refused(size: int = 1, name: str = 'refused', **overrides: Any) -> None:
    arguments: dict[str, Any] = {
        'namespace': 'refused',
        'image': OPERAND,
        'dbname': 'app',
        'origin': Empty(),
        'architecture': 'amd64',
        'resources': RESOURCES,
        'constraints': CONSTRAINTS,
        'writer_key': writer_key('refused'),
        'drill': Drill(table='asset'),
        'drill_image': DRILL_IMAGE,
        **overrides,
    }
    _ = database('refused', name, size, WEEKDAY, **arguments)


@pytest.mark.parametrize(
    'overrides',
    [
        {'size': 0},
        {'drill': Drill(table='asset; drop table asset')},
        {'drill': Drill(table='asset', extensions=("vector'",))},
        # The database label carries the database's name onto every pod, the
        # drill's included.
        {'name': 'two\nlines'},
    ],
    ids=[
        'no size',
        'a table that is no name',
        'an extension that is no name',
        'a held label value with a newline',
    ],
)
def test_what_a_database_cannot_be_is_refused_before_anything_is_declared(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _refused(**overrides)


def test_a_legacy_store_its_google_credential_cannot_read_is_refused() -> None:
    with pytest.raises(ValueError):
        _ = LegacyStore(destination_path='s3://elsewhere', server_name='a', key='k', ciphertext='v')


def test_a_database_handed_another_row_than_its_namespaces_barman_writer_key_is_refused() -> None:
    """Its namespace's VolSync key is sealed to another name, and would not open under the store's."""
    barman = conventions.sealed.writer_key('refused', conventions.BackupFamily.BARMAN)
    volsync = Ciphertext(
        conventions.sealed.writer_key('refused', conventions.BackupFamily.VOLSYNC), writer_key_data('refused')
    )
    with pytest.raises(ValueError, match=f'{barman.name!r} .* read for {volsync.value.name!r}'):
        _refused(writer_key=volsync)


# -- The drill, run ---------------------------------------------------------------------

#: The fake `kubectl`, run by the image's own `python3`: it logs each command
#: line, as JSON after `CALL`, on the stderr of the drill that called it, its
#: parent, and answers what the drill asks as `$FAKE_*` says the recovered
#: cluster is. `FAKE_EXEC_FAIL` names the queries that fail as `psql` does:
#: `all` of them, as a database that does not exist, or the `table`'s, as a
#: relation that does not. `FAKE_WAIT_HANG` holds the wait for the cluster
#: until the process is killed.
FAKE_KUBECTL = r"""#!/usr/bin/python3
import json, os, sys, time
args = sys.argv[1:]
with open(f'/proc/{os.getppid()}/fd/2', 'a') as log:
    log.write('kubectl-call: ' + json.dumps(args) + '\n')
verb = args[0]
if verb == 'wait':
    if os.environ.get('FAKE_WAIT_HANG') == '1':
        time.sleep(3600)
    sys.exit(0 if os.environ['FAKE_READY'] == '1' else 1)
if verb == 'get' and args[1] == 'pods':
    print(os.environ['FAKE_POD'])
elif verb == 'exec':
    query = args[-1]
    failing = os.environ.get('FAKE_EXEC_FAIL', '')
    if failing == 'all':
        sys.exit('psql: error: FATAL:  database "app" does not exist')
    if query == 'select 1':
        print(1)
    elif query == 'select pg_is_in_recovery()':
        print(os.environ['FAKE_IN_RECOVERY'])
    elif query == 'select extname from pg_extension':
        print('\n'.join(os.environ['FAKE_EXTENSIONS'].split()))
    elif query.startswith('select count(*) from '):
        if failing == 'table':
            sys.exit('ERROR:  relation "Expense" does not exist')
        print(os.environ['FAKE_ROWS'])
    else:
        sys.exit(f'the fake answers no query {query!r}')
"""

#: What the recovered cluster is unless a case says otherwise: ready, with a
#: primary, out of recovery, with rows and every extension the drill checks.
RECOVERED = {
    'FAKE_READY': '1',
    'FAKE_POD': 'pod/ledger-drill-1',
    'FAKE_IN_RECOVERY': 'f',
    'FAKE_ROWS': '42',
    'FAKE_EXTENSIONS': 'plpgsql pg_cron cube',
}

#: The recovery that is as `RECOVERED` says.
WHOLE = 'a whole recovery'
#: Each recovery the drill finds wanting: how it differs from `RECOVERED`, and
#: what the drill says of it.
WANTING: Mapping[str, tuple[Mapping[str, str], str]] = {
    'never ready': ({'FAKE_READY': '0'}, 'ledger-drill did not become ready'),
    'no primary': ({'FAKE_POD': ''}, 'ledger-drill has no primary'),
    'still in recovery': ({'FAKE_IN_RECOVERY': 't'}, 'ledger-drill is still in recovery'),
    'no rows': ({'FAKE_ROWS': '0'}, 'Expense holds no rows'),
    'an extension missing': ({'FAKE_EXTENSIONS': 'plpgsql pg_cron'}, 'the extension cube is missing'),
    'a table that cannot be read': ({'FAKE_EXEC_FAIL': 'table'}, 'Expense could not be read in app'),
    'a database that does not answer': ({'FAKE_EXEC_FAIL': 'all'}, 'app does not answer in ledger-drill-1'),
}
#: A recovery wanting in three things at once.
TABLE_AND_EXTENSIONS = 'a table that cannot be read and no extension'
#: Every recovery the drill is run against to its own end, by name.
RECOVERIES: Mapping[str, Mapping[str, str]] = {
    WHOLE: {},
    **{name: recovered for name, (recovered, _) in WANTING.items()},
    TABLE_AND_EXTENSIONS: {'FAKE_EXEC_FAIL': 'table', 'FAKE_EXTENSIONS': 'plpgsql'},
}

#: The label a container started here carries, the census of what a run left.
LABEL = f'kluster-test={Path(__file__).stem}'
#: Stop-losses, which nothing asserts on: one run of the drill against the
#: fake, the wait for the drill's first wait, and a case that reads one of
#: `RECOVERIES`, any of which can be the one that runs them all. That case
#: checks for the image, pulls it, runs the container and removes it.
DRILL_TIMEOUT = 30
RUN_TIMEOUT = 60
DRILLS_TIMEOUT = COMMAND_TIMEOUT + len(RECOVERIES) * DRILL_TIMEOUT
DRILLS_CASE_TIMEOUT = COMMAND_TIMEOUT + PULL_TIMEOUT + DRILLS_TIMEOUT + COMMAND_TIMEOUT


@pytest.fixture(scope='module', name='drill_image')
def drill_image_fixture() -> str:
    """The drill's image, pulled by its digest."""
    pinned_image.require_podman("the restore drill runs under its own image's `python3`")
    return pinned_image.pulled(DRILL_IMAGE)


#: What the fake writes ahead of each command line it logs, on the drill's own
#: stderr, which is the one place both the drill's lines and its own reach the
#: case: the drill captures every `kubectl`'s output.
CALL = 'kubectl-call: '


@dataclass(frozen=True)
class Drilled:
    """A run of the declared drill, as the image's `python3` runs it, against the fake."""

    status: int
    stdout: str
    stderr: str
    calls: list[list[str]]

    @classmethod
    def read(cls, status: int, stdout: str, stderr: str) -> Drilled:
        """The run whose two streams are given, the fake's log taken out of its stderr."""
        lines = stderr.splitlines()
        calls = [json.loads(line.removeprefix(CALL)) for line in lines if line.startswith(CALL)]
        return cls(status, stdout, '\n'.join(line for line in lines if not line.startswith(CALL)), calls)


@dataclass(frozen=True)
class Drills:
    """The drill's runs against `RECOVERIES`: the line of each that ended, by the recovery's name, and the container's stderr."""

    ended: Mapping[str, tuple[str, str, str]]
    said: str

    def of(self, recovery: str) -> Drilled:
        """The run against `recovery`, which fails the case where the container ended before the run did."""
        assert recovery in self.ended, f'the container ended before the drill against {recovery!r} did: {self.said}'
        status, *streams = self.ended[recovery]
        stdout, stderr = (base64.b64decode(it).decode() for it in streams)
        return Drilled.read(int(status), stdout, stderr)


#: The directory of the fake, which is the suite's own: the pod has none.
FAKE = '/fake'

#: Prints every directory the container's user can write in.
WRITABLE = r"""
import os
for path, below, _ in os.walk('/'):
    if path in ('/proc', '/sys'):
        below.clear()
    elif os.access(path, os.W_OK):
        print(path)
"""


class DrillContainer:
    """The declared CronJob's container as a container of the drill's image: its command, environment and files.

    The ConfigMap's files and the fake are written by a shell ahead of the
    drill into memory-backed mounts at the declared paths, from the
    container's environment. Nothing is mounted from the host, whose
    temporary directory a rootless podman need not see.
    """

    def __init__(self, declared: Recorder, image: str) -> None:
        cronjob = one(declared, CRONJOB, 'ledger')
        container = drill_container(cronjob)
        user = drill_pod(cronjob)['spec']['securityContext']
        files = drill_files(declared, cronjob)
        mounts = {it['name']: it['mountPath'] for it in container['volumeMounts']}
        written = {f'{mounts["drill"]}/{name}': text for name, text in files.items()} | {
            f'{FAKE}/kubectl': FAKE_KUBECTL
        }
        self.image = image
        self.command = list(container['command'])
        self.name = f'kluster-test-drill-{uuid.uuid4().hex[:12]}'
        self.environment = {
            **environment(container),
            'PATH': f'{FAKE}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
            **{f'WRITTEN_{at}': text for at, text in enumerate(written.values())},
            **RECOVERED,
        }
        self.setup = ' && '.join(
            [
                *(f'printf %s "$WRITTEN_{at}" > {path}' for at, path in enumerate(written)),
                f'chmod 755 {FAKE}/kubectl',
            ]
        )
        self.options = [
            '--name', self.name, '--label', LABEL, process_sessions.LOG_TO_FILE, '--timeout', str(CONTAINER_TIMEOUT),
            '--pull', 'never', '--network', 'none', '--read-only',
            '--user', f'{int(user["runAsUser"])}:{int(user["runAsGroup"])}',
            *(arg for path in {mounts['scratch'], mounts['drill'], FAKE} for arg in ('--tmpfs', f'{path}:rw,exec,mode=1777')),
        ]  # fmt: skip

    def _podman_run(self, script: str, *options: str, **recovered: str) -> list[str]:
        """The `podman run` of `script` by the container's shell, which is handed the drill's command as its arguments."""
        return [
            'podman', 'run', *options, *self.options,
            *(arg for key, value in {**self.environment, **recovered}.items() for arg in ('--env', f'{key}={value}')),
            '--entrypoint', '/bin/sh', self.image, '-c', script, 'sh', *self.command,
        ]  # fmt: skip

    def run_against(self, recoveries: Mapping[str, Mapping[str, str]]) -> Drills:
        """The drill against each of `recoveries` in turn, each run finding what it would find in a container to itself.

        Ahead of a run, every process an earlier one left is killed, what the
        container's user owns in each directory it can write in is deleted,
        and the files are laid out anew; one that is still there, or a layout
        that fails, ends the container. `timeout` executes the drill's
        command, as the pod's runtime does, whatever a shell makes of its
        first word. The drill's two streams go to files of the run's own, its
        stderr opened to append, as the fake opens it. A run that ended is
        one line of the container's output: its status, the two files and the
        recovery's name. The shell is PID 1 here rather than the drill, which
        waits for each process it starts and is sent no signal.
        """
        stdout, stderr = f'{FAKE}/stdout', f'{FAKE}/stderr'
        steps = [f'writable=$(python3 -c {shlex.quote(WRITABLE)}) || exit', 'user=$(id -u)']
        for name, recovered in recoveries.items():
            says = ' '.join(f'{key}={shlex.quote(value)}' for key, value in recovered.items())
            steps += [
                'kill -KILL -1 2>/dev/null',
                'find $writable -mindepth 1 -user "$user" -delete',
                # The image's `find` exits 0 where a deletion was refused.
                '[ -z "$(find $writable -mindepth 1 -user "$user")" ] || exit',
                f'{{ {self.setup}; }} || exit',
                f'{says} timeout -s KILL {DRILL_TIMEOUT} "$@" > {stdout} 2>> {stderr}',
                f'echo "$?" "$(base64 -w 0 {stdout})" "$(base64 -w 0 {stderr})" {shlex.quote(name)}',
            ]
        with process_sessions.removing(self.name, timeout=COMMAND_TIMEOUT):
            done = process_sessions.run(self._podman_run('\n'.join(steps), '--rm'), text=True, timeout=DRILLS_TIMEOUT)
        # A line cut short has no newline, and is the split's last.
        lines = [line.split(' ', 3) for line in done.stdout.split('\n')[:-1]]
        ended = {name: (status, out, errors) for status, out, errors, name in lines}
        return Drills(ended, done.stderr)

    def _logs(self) -> tuple[str, str]:
        logs = process_sessions.run(['podman', 'logs', self.name], text=True, timeout=COMMAND_TIMEOUT, check=True)
        return logs.stdout, logs.stderr

    def run_stopped(self) -> Drilled:
        """A run whose wait hangs, sent TERM, as the kubelet does at the Job's deadline, once the wait has started.

        The shell hands its process to the drill's command, which runs as
        PID 1 as it does in the pod. The container carries no `--rm`, since
        its log is read after it has ended.
        """
        with process_sessions.removing(self.name, timeout=COMMAND_TIMEOUT):
            started = process_sessions.run(
                self._podman_run(f'{self.setup} && exec "$@"', '--detach', FAKE_WAIT_HANG='1'),
                text=True,
                timeout=RUN_TIMEOUT,
            )
            assert started.returncode == 0, started.stderr
            bound = time.monotonic() + RUN_TIMEOUT
            while not any(call[0] == 'wait' for call in Drilled.read(0, *self._logs()).calls):
                assert time.monotonic() < bound, 'the drill never started waiting for its cluster'
                time.sleep(0.2)
            _ = process_sessions.run(
                ['podman', 'kill', '--signal', 'TERM', self.name], timeout=COMMAND_TIMEOUT, check=True
            )
            waited = process_sessions.run(['podman', 'wait', self.name], text=True, timeout=RUN_TIMEOUT, check=True)
            return Drilled.read(int(waited.stdout.strip()), *self._logs())


@pytest.fixture(scope='module')
def drills(declared: Recorder, drill_image: str) -> Drills:
    """The declared drill run against each of `RECOVERIES`, in one container."""
    return DrillContainer(declared, drill_image).run_against(RECOVERIES)


def _removed_last(drilled: Drilled) -> None:
    """The run ended by removing the recovered cluster, its claims before it, whatever happened before."""
    *_, removal = drilled.calls
    assert removal[:3] == ['delete', 'cluster', 'ledger-drill']
    assert '--cascade=foreground' in removal


def _queried(drilled: Drilled) -> list[str]:
    return [call[-1] for call in drilled.calls if call[0] == 'exec']


@pytest.mark.timeout(DRILLS_CASE_TIMEOUT)
def test_a_drill_that_recovers_a_database_with_its_rows_and_extensions_passes(drills: Drills) -> None:
    drilled = drills.of(WHOLE)
    verbs = [call[0] for call in drilled.calls]

    assert drilled.status == 0, drilled.stderr
    assert verbs[0] == 'delete'
    assert verbs.index('apply') < verbs.index('wait') < verbs.index('exec')
    assert drilled.stdout.splitlines()[-1] == 'passed: app recovered, Expense holds 42 rows'
    _removed_last(drilled)


@pytest.mark.timeout(DRILLS_CASE_TIMEOUT)
@pytest.mark.parametrize('recovery', list(WANTING))
def test_a_drill_that_finds_the_recovery_wanting_fails_naming_why_and_removes_what_it_made(
    drills: Drills, recovery: str
) -> None:
    _, found = WANTING[recovery]
    drilled = drills.of(recovery)
    failures = [line for line in drilled.stderr.splitlines() if line.startswith('FAIL: ')]

    assert drilled.status == 1, drilled.stdout + drilled.stderr
    assert any(found in line for line in failures), failures
    _removed_last(drilled)


@pytest.mark.timeout(DRILLS_CASE_TIMEOUT)
def test_a_table_that_cannot_be_read_leaves_the_other_checks_to_run(drills: Drills) -> None:
    """Each check fails on a line of its own, so one that fails does not hide the next."""
    drilled = drills.of(TABLE_AND_EXTENSIONS)
    failures = [line for line in drilled.stderr.splitlines() if line.startswith('FAIL: ')]

    assert 'select extname from pg_extension' in _queried(drilled)
    assert len(failures) == 3, failures


@pytest.mark.timeout(DRILLS_CASE_TIMEOUT)
def test_a_database_that_does_not_answer_is_reported_as_that_and_nothing_else(drills: Drills) -> None:
    """A wrong database name is not a recovery that failed: the reachability check stops the run before the checks."""
    drilled = drills.of('a database that does not answer')
    failures = [line for line in drilled.stderr.splitlines() if line.startswith('FAIL: ')]

    assert _queried(drilled) == ['select 1']
    assert len(failures) == 1, failures
    assert 'does not exist' in failures[0]


def test_a_drill_stopped_at_its_deadline_still_removes_its_cluster(declared: Recorder, drill_image: str) -> None:
    """The kubelet's TERM to the pod's PID 1, mid-wait, ends the run by removing the throwaway cluster."""
    drilled = DrillContainer(declared, drill_image).run_stopped()

    assert drilled.status == 1, drilled.stdout + drilled.stderr
    assert any('stopped by SIGTERM' in line for line in drilled.stderr.splitlines()), drilled.stderr
    _removed_last(drilled)


# -- The drill, admitted ------------------------------------------------------------------
#
# The drills' policy is judged by the API server the cluster runs
# (`tests/control_plane.py`).

#: The policy's types, and the one CRD the policy is about.
ADMISSION_POLICY = 'kubernetes:admissionregistration.k8s.io/v1:ValidatingAdmissionPolicy'
ADMISSION_BINDING = 'kubernetes:admissionregistration.k8s.io/v1:ValidatingAdmissionPolicyBinding'
CLUSTER_DEFINITION = 'clusters.postgresql.cnpg.io'
#: The definitions the program's custom resources are generated from.
BUNDLE = Path(__file__).resolve().parents[1] / 'packages' / 'crds' / 'crds.yaml'

#: The account of the database operator, which updates every `Cluster`.
OPERATOR = f'system:serviceaccount:{conventions.CNPG_NAMESPACE}:cloudnative-pg'
#: A namespace that holds no database, and so no drill's parameters.
BARE = 'bare'


def test_the_etcd_pin_is_the_image_the_pinned_talos_release_runs() -> None:
    """The server a policy is judged by keeps its state in the `etcd` the cluster runs, whose release is Talos' to choose."""
    pin = CONTROL_PLANE_PINS['etcd']
    release = default_images()['etcd']

    assert (pin.repository, pin.tag) == (release.repository, release.tag), (
        f'move the `etcd` entry of CONTROL_PLANE_PINS, in tests/control_plane.py, to '
        f'{release.repository}:{release.tag} and the digest the registry serves for it'
    )


def definition(name: str) -> dict[str, Any]:
    """The bundled definition `name`, as the cluster installs it."""
    for document in yaml.safe_load_all(BUNDLE.read_text()):
        if isinstance(document, dict) and cast('dict[str, Any]', document).get('metadata', {}).get('name') == name:
            return cast('dict[str, Any]', document)
    raise AssertionError(f'{BUNDLE} defines no {name}')


def refused(done: subprocess.CompletedProcess[str]) -> bool:
    """Whether the drills' policy refused the request, as the server words a policy's refusal."""
    return done.returncode != 0 and f"ValidatingAdmissionPolicy '{DRILL_POLICY}'" in done.stderr


def drill_account(monitor: Recorder, namespace: str, database: str | None = None) -> str:
    """The user name the drill's pod calls the API as: its service account's (Kubernetes' authentication docs)."""
    account = drill_pod(drill_cronjob(monitor, namespace, database))['spec']['serviceAccountName']
    return f'system:serviceaccount:{namespace}:{account}'


@pytest.fixture(scope='module')
def apiserver(declared: Recorder, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ApiServer]:
    """The control plane's API server, holding the drills' policy and the parameters of every declared drill."""
    pinned_image.require_podman("the drills' policy is judged by the API server image the cluster runs")
    files = tmp_path_factory.mktemp('apiserver')
    with control_plane.running(LABEL, files) as running:
        running.defined(definition(CLUSTER_DEFINITION))
        namespaces = {'ledger', 'pair', BARE}
        for namespace in sorted(namespaces):
            _ = running.must('create', 'namespace', namespace)
        for parameters in of_type_labelled(declared, CONFIGMAP, DRILL_ADMISSION_LABEL):
            if parameters['metadata']['namespace'] in namespaces:
                _ = running.must('create', '-f', '-', document=typed('v1', 'ConfigMap', parameters))
        group = 'admissionregistration.k8s.io/v1'
        _ = running.must(
            'create', '-f', '-',
            document=typed(group, 'ValidatingAdmissionPolicy', declared.inputs_of('drill-admission', ADMISSION_POLICY)),
        )  # fmt: skip
        _ = running.must(
            'create', '-f', '-',
            document=typed(
                group, 'ValidatingAdmissionPolicyBinding', declared.inputs_of('drill-admission', ADMISSION_BINDING)
            ),
        )  # fmt: skip
        # The server takes in a policy behind its informers, so the first
        # requests can come before it judges; this is the first it refuses.
        stray = renamed(drill_manifest(declared, 'ledger'), 'ledger-stray')
        until(lambda: refused(running.created(stray, drill_account(declared, 'ledger'))), 'the policy did not judge')
        yield running


def of_type_labelled(monitor: Recorder, typ: str, label: str) -> list[dict[str, Any]]:
    return [it.inputs for it in monitor.of_type(typ) if label in it.inputs['metadata'].get('labels', {})]


def changed(
    manifest: Mapping[str, Any], path: tuple[str, ...], entries: Mapping[str, str], *, merged: bool = True
) -> dict[str, Any]:
    """`manifest` with the map at `path` merged with `entries`, or replaced by them where not `merged`."""
    copied = cast('dict[str, Any]', json.loads(json.dumps(manifest)))
    at = copied
    for key in path[:-1]:
        at = at.setdefault(key, {})
    at[path[-1]] = {**at.get(path[-1], {}), **entries} if merged else dict(entries)
    return copied


def swapped(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """`manifest` with an inherited label of its own, other than the API client label, traded for the mail sender label."""
    own = dict(manifest['spec']['inheritedMetadata']['labels'])
    del own[next(key for key in sorted(own) if key not in conventions.API_CLIENT_LABEL)]
    return changed(manifest, INHERITED_LABELS, {**own, **conventions.MAIL_SENDER_LABEL}, merged=False)


def renamed(manifest: Mapping[str, Any], name: str) -> dict[str, Any]:
    copied = cast('dict[str, Any]', json.loads(json.dumps(manifest)))
    copied['metadata']['name'] = name
    return copied


INHERITED_LABELS = ('spec', 'inheritedMetadata', 'labels')
INHERITED_ANNOTATIONS = ('spec', 'inheritedMetadata', 'annotations')
OWN_LABELS = ('metadata', 'labels')
OWN_ANNOTATIONS = ('metadata', 'annotations')
#: The annotation CloudNativePG applies to each instance pod as a JSON patch
#: (`buildInstance` in its `pkg/specs/pods.go`, at v1.30.0), and the
#: annotation client-side `kubectl apply` writes what it applied under.
POD_PATCH = 'cnpg.io/podPatch'
LAST_APPLIED = 'kubectl.kubernetes.io/last-applied-configuration'


def pod_patch(labels: Mapping[str, str]) -> dict[str, str]:
    """A pod patch that adds `labels` to the instance pod: one JSON patch `add` per label, its key escaped as RFC 6901 has it."""
    escaped = {key.replace('~', '~0').replace('/', '~1'): value for key, value in labels.items()}
    return {
        POD_PATCH: json.dumps(
            [{'op': 'add', 'path': f'/metadata/labels/{key}', 'value': value} for key, value in escaped.items()]
        )
    }


def applied_by_kubectl(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """`manifest` as client-side `kubectl apply` sends it: carrying itself as the configuration it applied."""
    return changed(manifest, OWN_ANNOTATIONS, {LAST_APPLIED: json.dumps(manifest)})


#: What differs from the drill's manifest on a field the policy holds, each a
#: change of the manifest: a label a grant is keyed on, on the cluster,
#: carried to its pods or patched onto them, beside its own labels or in
#: place of one of them; its labels taken away or naming another database;
#: and another name, its database's own among them, which in this suite is
#: its namespace's.
NOT_THE_MANIFESTS: Mapping[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
    'the mail sender label inherited': lambda it: changed(it, INHERITED_LABELS, conventions.MAIL_SENDER_LABEL),
    'the mail sender label on the cluster': lambda it: changed(it, OWN_LABELS, conventions.MAIL_SENDER_LABEL),
    'the API client label on the cluster': lambda it: changed(it, OWN_LABELS, conventions.API_CLIENT_LABEL),
    'the mail sender label as an inherited annotation': lambda it: changed(
        it, INHERITED_ANNOTATIONS, conventions.MAIL_SENDER_LABEL
    ),
    'a pod patch that adds the mail sender label': lambda it: changed(
        it, OWN_ANNOTATIONS, pod_patch(conventions.MAIL_SENDER_LABEL)
    ),
    'the same pod patch beside the annotation kubectl apply writes': lambda it: changed(
        applied_by_kubectl(it), OWN_ANNOTATIONS, pod_patch(conventions.MAIL_SENDER_LABEL)
    ),
    'one of its inherited labels traded for the mail sender label': swapped,
    'its inherited labels taken away': lambda it: changed(it, INHERITED_LABELS, {}, merged=False),
    'its database label naming another database': lambda it: changed(it, INHERITED_LABELS, {DATABASE_LABEL: 'other'}),
    'another name': lambda it: renamed(it, f'{it["metadata"]["name"]}-2'),
    "the database's name": lambda it: renamed(it, it['metadata']['namespace']),
}


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize(('namespace', 'database'), [('ledger', None), ('pair', 'alpha'), ('pair', 'beta')])
def test_a_drill_is_admitted_to_create_the_cluster_its_manifest_names(
    declared: Recorder, apiserver: ApiServer, namespace: str, database: str | None
) -> None:
    """The manifest the drill applies, by the account it runs as: alone in its namespace, and beside another database."""
    done = apiserver.created(
        drill_manifest(declared, namespace, database), drill_account(declared, namespace, database)
    )

    assert done.returncode == 0, done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_drill_is_admitted_with_the_annotation_its_kubectl_apply_writes(
    declared: Recorder, apiserver: ApiServer
) -> None:
    """The drill applies its manifest with client-side `kubectl apply`, which records it on the cluster as an annotation."""
    done = apiserver.created(applied_by_kubectl(drill_manifest(declared, 'ledger')), drill_account(declared, 'ledger'))

    assert done.returncode == 0, done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('change', list(NOT_THE_MANIFESTS))
def test_a_drill_is_refused_a_cluster_that_differs_from_its_manifest_where_the_policy_holds_it(
    declared: Recorder, apiserver: ApiServer, change: str
) -> None:
    """A poisoned drill image holds the drill's token, and a cluster's metadata reaches the pods the operator starts."""
    document = NOT_THE_MANIFESTS[change](drill_manifest(declared, 'ledger'))

    assert refused(done := apiserver.created(document, drill_account(declared, 'ledger'))), done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_drill_is_refused_the_cluster_of_the_other_database_in_its_namespace(
    declared: Recorder, apiserver: ApiServer
) -> None:
    """Each database's parameters hold its own drill, and the binding holds a request to all of them at once."""
    done = apiserver.created(drill_manifest(declared, 'pair', 'beta'), drill_account(declared, 'pair', 'alpha'))

    assert refused(done), done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('user', [ADMIN, OPERATOR])
def test_a_namespace_holding_no_parameters_is_not_judged(declared: Recorder, apiserver: ApiServer, user: str) -> None:
    """The program may create a database's cluster before the parameters beside it, which nothing orders it behind."""
    document = {**drill_manifest(declared, 'ledger'), 'metadata': {'name': 'first', 'namespace': BARE}}

    assert (done := apiserver.created(document, user)).returncode == 0, done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('user', [ADMIN, OPERATOR, 'system:serviceaccount:ledger:default'])
def test_every_other_account_is_not_judged(declared: Recorder, apiserver: ApiServer, user: str) -> None:
    """The program, the operator and a namespace's other accounts write clusters the policy is no judge of."""
    manifest = drill_manifest(declared, 'ledger')
    for change, made in NOT_THE_MANIFESTS.items():
        done = apiserver.created(made(manifest), user)
        assert done.returncode == 0, (change, done.stderr)


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_drill_is_refused_a_change_of_what_the_policy_holds(declared: Recorder, apiserver: ApiServer) -> None:
    """The role patches the drill's cluster, so an update is judged as a create is."""
    manifest = drill_manifest(declared, 'ledger')
    name, namespace = manifest['metadata']['name'], manifest['metadata']['namespace']
    account = drill_account(declared, 'ledger')
    _ = apiserver.must('create', '-f', '-', document=manifest)
    try:
        patch = ['patch', 'cluster', name, '-n', namespace, '--dry-run=server', '--type=merge', '-p']
        widened = json.dumps({'spec': {'inheritedMetadata': {'labels': dict(conventions.MAIL_SENDER_LABEL)}}})
        kept = json.dumps({'metadata': {'annotations': {LAST_APPLIED: json.dumps(manifest)}}})

        assert refused(done := apiserver.kubectl(*patch, widened, user=account)), done.stderr
        assert (done := apiserver.kubectl(*patch, kept, user=account)).returncode == 0, done.stderr
    finally:
        _ = apiserver.must('delete', 'cluster', name, '-n', namespace, '--wait=true')
