"""The application base's database, declared against mocks, its archive read by its sidecar's own barman, its restore drill run under its image's `python3`, and the drill's admission judged by the cluster's API server.

Every database here is the test's own, each in a namespace of its own beside
an application namespace that declares the database's API clients, so what is
held is how a database's arguments decide what is emitted. The retention
class is the test's own too, with a schedule and counts no class of
`conventions` carries.

Literals written here are the upstream projects' contracts: CloudNativePG's
and the Barman Cloud plugin's fields, the definition's six-field schedule,
Cilium's policy fields, the operator's name for a cluster's first pod,
`kubectl`'s and `psql`'s command lines, which the fake `kubectl` answers,
S3's answers and barman's names for what an archive holds, and the API
server's flags, a service account's user name and the words the server
refuses a request in.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
import shlex
import subprocess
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
import waiting
import yaml
from control_plane import ADMIN, CASE_TIMEOUT, CONTROL_PLANE_PINS, READY_TIMEOUT, ApiServer, typed
from mock_monitor import Autonaming, Recorder, declaring, run_with
from node_selection import matches
from pinned_image import COMMAND_TIMEOUT, PULL_TIMEOUT
from pod_containers import Placed, create, podman
from rendered_pods import CONFIG_MAP, config_files, container_of, environment, in_namespace, mount_path, the_one
from shared_container import cleared
from talos_images import default_images

from kluster import conventions
from kluster.components.apps.database import (
    API_CLIENTS,
    DATABASE_LABEL,
    DRILL_ADMISSION_LABEL,
    DRILL_POLICY,
    Database,
    Drill,
    Empty,
    ExtensionImage,
    ManagedExtension,
    OwnArchive,
    database,
    drill_admission,
    drill_job,
    recovery_window,
)
from kluster.components.monitoring.operator_objects import type_token
from kluster.lib.k8s import (
    UNCONSTRAINED,
    Architecture,
    Ciphertext,
    Constraints,
    Cpu,
    Estimate,
    Memory,
    Resources,
    application_namespace,
    at_home,
    on_architecture,
)
from kluster.lib.versions import ImagePin

CLUSTER = 'crds:postgresql.cnpg.io/v1:Cluster'
DATABASE = 'crds:postgresql.cnpg.io/v1:Database'
SCHEDULED_BACKUP = 'crds:postgresql.cnpg.io/v1:ScheduledBackup'
OBJECT_STORE = 'crds:barmancloud.cnpg.io/v1:ObjectStore'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
CRONJOB = 'kubernetes:batch/v1:CronJob'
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
EXT_IMAGE = ImagePin('registry.example.invalid/vchord', '18-1.1.1', f'sha256:{"b" * 64}')
EXT_IMAGE_2 = ImagePin('registry.example.invalid/pg-cron', '18-1.6.7', f'sha256:{"c" * 64}')
#: The pin of the drill's image, whose `python3` runs its script.
DRILL_IMAGE = pinned_image.pinned('database-restore-drill')
#: The pin each image the drill is declared with stands for.
PINS = {str(DRILL_IMAGE): 'database-restore-drill'}

RESOURCES = Resources(Memory(request=256, limit=512), Cpu(request=100, limit=1000), Estimate("a test's figures"))
#: The application's constraints, which its database is handed.
CONSTRAINTS = at_home('mounts something only the home site reaches')


def writer_key_data(namespace: str) -> dict[str, str]:
    """The ciphertext a namespace's writer key holds, naming the namespace."""
    return {'AWS_ACCESS_KEY_ID': f'{namespace}-id', 'AWS_SECRET_ACCESS_KEY': f'{namespace}-secret'}


def writer_key(namespace: str) -> Ciphertext:
    """A namespace's sealed writer key of the barman family (`writer_key_data`)."""
    return Ciphertext(
        conventions.sealed.writer_key(namespace, conventions.BackupFamily.BARMAN), writer_key_data(namespace)
    )


def declare(name: str, namespace: str, cluster: str | None = None, **overrides: Any) -> Database:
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
    return database(name, cluster or namespace, 3, WEEKDAY, **arguments)


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """An empty database, one of its own archive, a free one, two in one namespace, ones with extensions/server_name, and the drills' policy."""
    monitor = await run_with(Autonaming(), stack='apps')
    async with declaring():
        _ = declare(
            'ledger',
            'ledger',
            shared_preload_libraries=('pg_cron',),
            parameters={'cron.database_name': 'app'},
            origin=Empty(application_sql=('CREATE EXTENSION pg_cron;',)),
        )
        _ = declare('standing', 'standing', origin=OwnArchive())
        _ = declare('free', 'free', constraints=UNCONSTRAINED, architecture='arm64')
        _ = declare('pair-a', 'pair', 'alpha')
        _ = declare('pair-b', 'pair', 'beta')
        _ = declare(
            'extended',
            'extended',
            origin=OwnArchive(),
            server_name='extended-pg18',
            extensions=(ExtensionImage('vchord', EXT_IMAGE), ExtensionImage('pg_cron', EXT_IMAGE_2)),
            managed_extensions=(ManagedExtension('vchord', '1.1.1'), ManagedExtension('uuid-ossp')),
        )
        _ = declare('ext-only', 'ext-only', extensions=(ExtensionImage('vchord', EXT_IMAGE),))
        _ = drill_admission('drill-admission')
    return monitor


def archiver(cluster: dict[str, Any]) -> dict[str, str]:
    """The parameters of the cluster's one WAL archiver."""
    (plugin,) = (it for it in cluster['spec'].get('plugins', []) if it.get('isWALArchiver'))
    return plugin['parameters']


def archive_path(monitor: Recorder, namespace: str, parameters: Mapping[str, str]) -> str:
    """Where a plugin's parameters point: its store's destination, and the server name under it."""
    store = the_one(monitor, OBJECT_STORE, parameters['barmanObjectName'], namespace=namespace)
    return f'{store["spec"]["configuration"]["destinationPath"]}/{parameters["serverName"]}'


def drill_manifest(monitor: Recorder, namespace: str, database: str | None = None) -> dict[str, Any]:
    """The cluster the drill of the namespace's one database recovers, or of `database` where the namespace holds two."""
    pod = drill_pod(drill_cronjob(monitor, namespace, database))
    container = container_of(pod)
    return json.loads(config_files(monitor, pod, container, namespace=namespace)[environment(container)['MANIFEST']])


def drill_cronjob(monitor: Recorder, namespace: str, database: str | None = None) -> dict[str, Any]:
    name = None if database is None else drill_job(namespace, database).cronjob
    return the_one(monitor, CRONJOB, name, namespace=namespace)


def drill_pod(cronjob: dict[str, Any]) -> dict[str, Any]:
    return cronjob['spec']['jobTemplate']['spec']['template']


# -- The archive -----------------------------------------------------------------------


@pytest.mark.parametrize('database', ['alpha', 'beta'])
def test_the_archive_is_the_namespaces_barman_path_of_the_databases_name(declared: Recorder, database: str) -> None:
    """The archiver writes under the `Cluster`'s name by default, and the drill reads there: the `repo_path` of the namespace and that name."""
    cluster = the_one(declared, CLUSTER, database, namespace='pair')
    (source,) = drill_manifest(declared, 'pair', database)['spec']['externalClusters']

    assert archive_path(declared, 'pair', archiver(cluster)) == (
        f's3://{conventions.BackupFamily.BARMAN.bucket}/{conventions.repo_path(conventions.BackupFamily.BARMAN, "pair", database)}'
    )
    assert source['plugin']['parameters'] == archiver(cluster)
    assert environment(container_of(drill_pod(drill_cronjob(declared, 'pair', database))))['SERVER'] == database


def test_explicit_server_name_moves_archive_and_drill_while_keeping_object_names(declared: Recorder) -> None:
    """An explicit `server_name` propagates to the archiver, recovery source and drill, leaving Kubernetes object names tied to `name`."""
    cluster = the_one(declared, CLUSTER, namespace='extended')
    store = the_one(declared, OBJECT_STORE, namespace='extended')
    backup = the_one(declared, SCHEDULED_BACKUP, namespace='extended')
    (recovery_source,) = cluster['spec']['externalClusters']
    (drill_source,) = drill_manifest(declared, 'extended')['spec']['externalClusters']
    drill_env = environment(container_of(drill_pod(drill_cronjob(declared, 'extended'))))

    assert cluster['metadata']['name'] == 'extended'
    assert store['metadata']['name'] == 'extended-backup'
    assert backup['metadata']['name'] == 'extended'
    assert backup['spec']['cluster']['name'] == 'extended'
    assert archiver(cluster) == {'barmanObjectName': 'extended-backup', 'serverName': 'extended-pg18'}
    assert archive_path(declared, 'extended', archiver(cluster)) == (
        f's3://{conventions.BackupFamily.BARMAN.bucket}/{conventions.repo_path(conventions.BackupFamily.BARMAN, "extended", "extended-pg18")}'
    )
    assert recovery_source['plugin']['parameters'] == archiver(cluster)
    assert drill_source['plugin']['parameters'] == archiver(cluster)
    assert drill_env['SERVER'] == 'extended-pg18'


@pytest.mark.asyncio
async def test_explicit_server_name_keeps_the_returned_database_handle() -> None:
    """Changing the archive server name does not rename the Service or owner Secret the application dials."""
    _ = await run_with(Autonaming(), stack='apps')
    async with declaring():
        handle = declare('renamed', 'renamed', server_name='renamed-pg18')

    assert handle == Database(host='renamed-rw', port=5432, owner_secret='renamed-app')


def test_imagevolume_extensions_are_emitted_on_cluster_and_drill_manifest(declared: Recorder) -> None:
    """OCI extension images appear on both the database and its drill manifest, including with no libraries or parameters, and emit nothing when empty."""
    expected_extended = [
        {'name': 'vchord', 'image': {'reference': str(EXT_IMAGE)}},
        {'name': 'pg_cron', 'image': {'reference': str(EXT_IMAGE_2)}},
    ]
    expected_only = [{'name': 'vchord', 'image': {'reference': str(EXT_IMAGE)}}]

    assert the_one(declared, CLUSTER, namespace='extended')['spec']['postgresql'] == {'extensions': expected_extended}
    assert drill_manifest(declared, 'extended')['spec']['postgresql'] == {'extensions': expected_extended}
    assert the_one(declared, CLUSTER, namespace='ext-only')['spec']['postgresql'] == {'extensions': expected_only}
    assert drill_manifest(declared, 'ext-only')['spec']['postgresql'] == {'extensions': expected_only}
    assert 'postgresql' not in the_one(declared, CLUSTER, namespace='standing')['spec']
    assert 'postgresql' not in drill_manifest(declared, 'standing')['spec']
    assert 'extensions' not in the_one(declared, CLUSTER, namespace='ledger')['spec']['postgresql']
    assert 'extensions' not in drill_manifest(declared, 'ledger')['spec']['postgresql']


def test_managed_extensions_declare_a_protected_cnpg_database_behind_its_cluster(declared: Recorder) -> None:
    """`managed_extensions` emits a protected `Database` CRD ordered behind its `Cluster`, and nothing when omitted."""
    db = the_one(declared, DATABASE, namespace='extended')

    assert db['metadata'] == {'name': 'extended-app', 'namespace': 'extended'}
    assert db['spec'] == {
        'cluster': {'name': 'extended'},
        'name': 'app',
        'owner': 'app',
        'ensure': 'present',
        'databaseReclaimPolicy': 'retain',
        'extensions': [
            {'name': 'vchord', 'ensure': 'present', 'version': '1.1.1'},
            {'name': 'uuid-ossp', 'ensure': 'present'},
        ],
    }
    assert 'version' not in db['spec']['extensions'][1]
    assert declared.options_of('extended-db', DATABASE).protect is True
    assert [urn for urn in declared.depends_on('extended-db', DATABASE) if urn.endswith(f'{CLUSTER}::extended')]
    for namespace in ('ledger', 'standing', 'ext-only'):
        assert in_namespace(declared, DATABASE, namespace) == [], namespace


def test_the_archive_is_written_with_the_namespaces_writer_key_at_the_buckets_endpoint(declared: Recorder) -> None:
    """The store reads both halves of the writer key, and the region, from the one Secret the key is sealed into."""
    store = the_one(declared, OBJECT_STORE, namespace='ledger')
    configuration = store['spec']['configuration']
    credentials = configuration['s3Credentials']
    secret = the_one(declared, SEALED_SECRET, credentials['accessKeyId']['name'], namespace='ledger')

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
    backup = the_one(declared, SCHEDULED_BACKUP, namespace='ledger')
    cluster = the_one(declared, CLUSTER, namespace='ledger')
    store = the_one(declared, OBJECT_STORE, namespace='ledger')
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


def test_a_database_that_lands_is_initialized_with_its_sql(declared: Recorder) -> None:
    cluster = the_one(declared, CLUSTER, namespace='ledger')
    initdb = cluster['spec']['bootstrap']['initdb']

    assert 'externalClusters' not in cluster['spec']
    assert initdb['database'] == initdb['owner'] == 'app'
    assert initdb['postInitApplicationSQL'] == ['CREATE EXTENSION pg_cron;']


#: The annotation under which barman archives into a path that lists an
#: archive, and the value that sets it (CloudNativePG's
#: `docs/src/labels_annotations.md`, at v1.30.0).
SKIP_EMPTY_ARCHIVE_CHECK = ('cnpg.io/skipEmptyWalArchiveCheck', 'enabled')


def skips_the_check(cluster: dict[str, Any]) -> bool:
    return SKIP_EMPTY_ARCHIVE_CHECK in cluster['metadata'].get('annotations', {}).items()


def test_a_database_of_its_own_archive_recovers_from_where_it_archives_and_skips_the_check(declared: Recorder) -> None:
    """Another store or server name is another history, and with the check the database recovers none: its archive is not empty."""
    cluster = the_one(declared, CLUSTER, namespace='standing')
    recovery = cluster['spec']['bootstrap']['recovery']
    (source,) = (it for it in cluster['spec']['externalClusters'] if it['name'] == recovery['source'])

    assert 'initdb' not in cluster['spec']['bootstrap']
    assert source['plugin'] == {
        'name': archiver_plugin(cluster['spec'])['name'],
        'parameters': archiver(cluster),
    }
    assert recovery['database'] == recovery['owner'] == 'app'
    assert skips_the_check(cluster)


def test_a_database_that_lands_keeps_the_check_for_an_empty_archive(declared: Recorder) -> None:
    """An archive already at its path is another database's, which a land would write its own history into."""
    assert not skips_the_check(the_one(declared, CLUSTER, namespace='ledger'))


def instance_pod(spec: Mapping[str, Any]) -> dict[str, Any]:
    """What the operator puts on an instance's pod from a `Cluster`'s spec: its node affinity, tolerations and priority."""
    affinity = spec.get('affinity', {})
    return {
        **({'affinity': {'nodeAffinity': affinity['nodeAffinity']}} if 'nodeAffinity' in affinity else {}),
        **({'tolerations': affinity['tolerations']} if 'tolerations' in affinity else {}),
        **({'priorityClassName': spec['priorityClassName']} if 'priorityClassName' in spec else {}),
    }


def test_a_database_runs_one_instance_with_its_resources(declared: Recorder) -> None:
    spec = the_one(declared, CLUSTER, namespace='ledger')['spec']

    assert declared.options_of('ledger', CLUSTER).protect is True
    assert spec['instances'] == 1
    assert spec['resources'] == RESOURCES.rendered()
    assert spec['imageName'] == str(OPERAND)
    assert spec['storage']['size'] == '3Gi'
    assert spec['postgresql'] == {'shared_preload_libraries': ['pg_cron'], 'parameters': {'cron.database_name': 'app'}}


@pytest.mark.parametrize(
    ('namespace', 'application', 'architecture'),
    [
        pytest.param('ledger', CONSTRAINTS, 'amd64', id='application at home'),
        pytest.param('free', UNCONSTRAINED, 'arm64', id='application free'),
    ],
)
def test_the_instance_and_the_drills_recovered_one_state_the_applications_constraints_and_the_databases_architecture(
    declared: Recorder, namespace: str, application: Constraints, architecture: Architecture
) -> None:
    """PostgreSQL reads a data directory or an archive on the architecture it was written on alone, and a claim of `local` binds on any node.

    The instance's claim keeps it to its node, so it runs at the held
    priority whatever its application's. The recovered instance's claim is
    made fresh each run and keeps it nowhere, so it runs at the
    application's: held for its architecture, a drill would preempt a
    serving pod.
    """
    stated = (application & on_architecture(architecture, 'its data directory')).pod_fields_json()
    instance = instance_pod(the_one(declared, CLUSTER, namespace=namespace)['spec'])
    recovered = instance_pod(drill_manifest(declared, namespace)['spec'])

    for pod in (instance, recovered):
        assert pod['affinity'] == stated['affinity']
        assert pod.get('tolerations') == stated.get('tolerations')
    assert instance['priorityClassName'] == conventions.HELD_PRIORITY_CLASS
    assert recovered.get('priorityClassName') == application.pod_fields_json().get('priorityClassName')


def test_an_instance_writes_in_the_class_that_caps_the_disk_etcd_shares(declared: Recorder) -> None:
    """The operator copies `inheritedMetadata` onto the instance's pod, and onto the drill's recovered instance's."""

    def annotations(spec: Mapping[str, Any]) -> dict[str, str]:
        return spec['inheritedMetadata'].get('annotations') or {}

    assert annotations(the_one(declared, CLUSTER, namespace='ledger')['spec']) == dict(
        conventions.ETCD_DISK_WRITER.pod_annotation
    )
    assert annotations(drill_manifest(declared, 'ledger')['spec']) == dict(conventions.ETCD_DISK_WRITER.pod_annotation)


def test_the_drills_pod_states_its_applications_constraints_and_no_hold(declared: Recorder) -> None:
    """It mounts no claim, so it is held only as its application is."""
    spec = drill_pod(the_one(declared, CRONJOB, namespace='ledger'))['spec']

    assert CONSTRAINTS.pod_fields_json().items() <= spec.items()


@pytest.mark.parametrize('namespace', ['ledger', 'standing'])
def test_a_database_and_its_drill_hold_one_instance_with_no_disruption_budget(
    declared: Recorder, namespace: str
) -> None:
    """A budget over one instance refuses every eviction of it, so a drain of its node would hang (operations.md §3)."""
    for spec in (the_one(declared, CLUSTER, namespace=namespace)['spec'], drill_manifest(declared, namespace)['spec']):
        assert spec['instances'] == 1
        assert spec['enablePDB'] is False


@pytest.mark.parametrize('namespace', ['ledger', 'standing'])
def test_every_store_holds_the_plugins_sidecar_to_a_cpu_limit(declared: Recorder, namespace: str) -> None:
    """The sidecar runs in every instance and every recovery, on a cloud node beside etcd too."""
    stores = in_namespace(declared, OBJECT_STORE, namespace)

    assert stores
    for store in stores:
        resources = store['spec']['instanceSidecarConfiguration']['resources']
        assert resources['limits']['cpu'], store['metadata']['name']


# -- A store that answers with a 5xx ------------------------------------------------------

#: Run by the sidecar image's own `python3`: a store that answers the first
#: read of each file with a 503, and barman's commands against it. The store
#: puts the file's checksum on its answer wherever the client asks for one, the
#: 503 included, as the store does that the defect was reported at
#: (boto/boto3#4754). It prints, as JSON, for the environment the container has
#: and for the same without what it is told of checksums, the base backups that
#: `barman-cloud-backup-list` lists, and what `barman-cloud-wal-restore` wrote,
#: or null. The client's waits between two tries are left out.
UNWELL_STORE = r"""
import base64, contextlib, http.server, io, json, os, pathlib, threading, types, zlib

import botocore.endpoint
from barman.clients import cloud_backup_list, cloud_walrestore

botocore.endpoint.time = types.SimpleNamespace(sleep=lambda _: None)

WAL = '000000010000000000000002'
OBJECTS = {
    'path/server/base/20261230T030000/backup.info':
        b'begin_time=2026-12-30 03:00:00+00:00\nend_time=2026-12-30 03:01:00+00:00\nstatus=DONE\n',
    f'path/server/wals/{WAL[:16]}/{WAL}': b'a segment',
}
LISTING = (
    '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated>'
    '{}</ListBucketResult>'
)
BASES = '<CommonPrefixes><Prefix>path/server/base/20261230T030000/</Prefix></CommonPrefixes>'
SEGMENTS = f'<Contents><Key>path/server/wals/{WAL[:16]}/{WAL}</Key></Contents>'
refused = set()


class Store(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_HEAD(self):
        self.answer(200, b'')

    def do_GET(self):
        path, _, query = self.path.removeprefix('/bucket').lstrip('/').partition('?')
        if 'list-type=2' in query:
            self.answer(200, LISTING.format(SEGMENTS if 'wals' in query else BASES).encode())
        elif path not in OBJECTS:
            self.answer(404, b'<Error><Code>NoSuchKey</Code></Error>')
        elif path not in refused:
            refused.add(path)
            self.answer(503, b'<Error><Code>ServiceUnavailable</Code></Error>', OBJECTS[path])
        else:
            self.answer(200, OBJECTS[path], OBJECTS[path])

    def answer(self, status, body, summed=None):
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        if summed is not None and self.headers['x-amz-checksum-mode'] == 'ENABLED':
            self.send_header('x-amz-checksum-crc32', base64.b64encode(zlib.crc32(summed).to_bytes(4)).decode())
        self.end_headers()
        self.wfile.write(body)


store = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Store)
threading.Thread(target=store.serve_forever, daemon=True).start()
at = ['--endpoint-url', f'http://127.0.0.1:{store.server_port}']


def read():
    refused.clear()
    with contextlib.redirect_stdout(io.StringIO()) as listed:
        cloud_backup_list.main([*at, '--format', 'json', 's3://bucket/path', 'server'])
    written = pathlib.Path('/tmp/wal')
    written.unlink(missing_ok=True)
    with contextlib.suppress(SystemExit):
        cloud_walrestore.main([*at, 's3://bucket/path', 'server', WAL, str(written)])
    return {
        'listed': [it['backup_id'] for it in json.loads(listed.getvalue())['backups_list']],
        'wal': written.read_text() if written.exists() else None,
    }


declared = read()
os.environ.pop('AWS_RESPONSE_CHECKSUM_VALIDATION', None)
print(json.dumps({'declared': declared, 'asking': read()}))
"""

#: A stop-loss, which nothing asserts on: the image's pull, its run and its removal.
UNWELL_STORE_CASE_TIMEOUT = PULL_TIMEOUT + 4 * COMMAND_TIMEOUT


@pytest.fixture(scope='module')
def read_from_an_unwell_store(declared: Recorder) -> dict[str, dict[str, Any]]:
    """What `UNWELL_STORE` prints, run in the sidecar's image under the environment the declared store gives the sidecar."""
    pinned_image.require_podman("barman reads a store that answers a 5xx in the plugin's sidecar image")
    image = pinned_image.pulled(pinned_image.BARMAN_CLOUD_SIDECAR)
    (store,) = in_namespace(declared, OBJECT_STORE, 'ledger')
    given = {
        **{it['name']: it['value'] for it in store['spec']['instanceSidecarConfiguration']['env']},
        'AWS_ACCESS_KEY_ID': 'an-id',
        'AWS_SECRET_ACCESS_KEY': 'a-secret',
        'AWS_REGION': 'a-region',
    }
    name = f'kluster-test-unwell-store-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        done = process_sessions.run(
            [
                'podman', 'run', '--rm', '--interactive', '--name', name, '--label', LABEL,
                '--timeout', str(pinned_image.CONTAINER_TIMEOUT), process_sessions.LOG_TO_FILE,
                '--network', 'none', '--http-proxy=false', *(f'--env={key}={value}' for key, value in given.items()),
                '--entrypoint', 'python3', image, '-',
            ],
            input=UNWELL_STORE, text=True, timeout=COMMAND_TIMEOUT,
        )  # fmt: skip
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.timeout(UNWELL_STORE_CASE_TIMEOUT)
def test_a_5xx_of_the_store_neither_hides_a_base_backup_nor_ends_a_recovery(
    read_from_an_unwell_store: dict[str, dict[str, Any]],
) -> None:
    """The setting is the sidecar's of each instance, each recovery and each drill, which all read the one `ObjectStore`."""
    assert read_from_an_unwell_store['declared'] == {'listed': ['20261230T030000'], 'wal': 'a segment'}


@pytest.mark.timeout(UNWELL_STORE_CASE_TIMEOUT)
def test_the_sidecars_client_still_fails_at_a_5xx_that_carries_a_checksum(
    read_from_an_unwell_store: dict[str, dict[str, Any]],
) -> None:
    """The defect `_STORE_CHECKSUMS` answers: red once a release tries such a `5xx` again by itself, and the layer goes."""
    assert read_from_an_unwell_store['asking'] == {'listed': [], 'wal': None}


# -- The pods and the API ---------------------------------------------------------------


def _api_denied(monitor: Recorder, namespace: str, labels: Mapping[str, str]) -> bool:
    """Whether the namespace's egress block denies a pod carrying `labels` the API's port on a node.

    The block names a label with its source, which for a pod's is `k8s`.
    """
    sourced = {f'k8s:{key}': value for key, value in labels.items()}
    port = str(conventions.MANAGEMENT_PORTS.kubernetes)
    block = the_one(monitor, POLICY, 'egress-block', namespace=namespace)
    for spec in block['specs']:
        for deny in spec.get('egressDeny', []):
            ports = [it['port'] for rule in deny.get('toPorts', []) for it in rule['ports']]
            if deny.get('toEntities') and ports == [port] and matches(spec['endpointSelector'], sourced):
                return True
    return False


@pytest.mark.parametrize('namespace', ['ledger', 'standing'])
def test_the_instances_and_the_drills_pods_reach_the_api_in_a_namespace_declaring_its_clients(
    declared: Recorder, namespace: str
) -> None:
    """Each pod that calls the API carries the label the namespace's declaration lets through, and only that opens it."""
    instances = the_one(declared, CLUSTER, namespace=namespace)['spec']['inheritedMetadata']['labels']
    recovered = drill_manifest(declared, namespace)['spec']['inheritedMetadata']['labels']
    drill = drill_pod(the_one(declared, CRONJOB, namespace=namespace))['metadata']['labels']

    assert _api_denied(declared, namespace, {})
    for labels in (instances, recovered, drill):
        assert not _api_denied(declared, namespace, labels), labels


@pytest.mark.parametrize('namespace', ['ledger', 'standing'])
def test_the_operator_reaches_every_instance_on_the_status_port_alone(declared: Recorder, namespace: str) -> None:
    """The namespace's default-deny admits no other namespace, and the operator reads each instance's status."""
    instances = the_one(declared, CLUSTER, namespace=namespace)['spec']['inheritedMetadata']['labels']
    recovered = drill_manifest(declared, namespace)['spec']['inheritedMetadata']['labels']
    drill = drill_pod(the_one(declared, CRONJOB, namespace=namespace))['metadata']['labels']
    (reach,) = (
        it
        for it in in_namespace(declared, POLICY, namespace)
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


@pytest.mark.parametrize('namespace', ['ledger', 'standing', 'extended'])
def test_the_drill_recovers_the_databases_instance_from_its_archive_and_archives_nowhere(
    declared: Recorder, namespace: str
) -> None:
    """A recovered cluster archiving under the database's server name would write over the database's archive."""
    cluster = the_one(declared, CLUSTER, namespace=namespace)['spec']
    manifest = drill_manifest(declared, namespace)
    recovered = manifest['spec']
    (source,) = (
        it for it in recovered['externalClusters'] if it['name'] == recovered['bootstrap']['recovery']['source']
    )

    assert manifest['metadata']['namespace'] == namespace
    assert recovered['bootstrap']['recovery']['database'] == recovered['bootstrap']['recovery']['owner'] == 'app'
    assert manifest['metadata']['name'] != the_one(declared, CLUSTER, namespace=namespace)['metadata']['name']
    assert 'plugins' not in recovered and 'backup' not in recovered
    assert source['plugin'] == {
        'name': archiver_plugin(cluster)['name'],
        'parameters': archiver(the_one(declared, CLUSTER, namespace=namespace)),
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
    cronjob = the_one(declared, CRONJOB, namespace='ledger')
    account = drill_pod(cronjob)['spec']['serviceAccountName']
    role = the_one(declared, ROLE, namespace='ledger')
    binding = the_one(declared, ROLE_BINDING, namespace='ledger')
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


@pytest.mark.parametrize('namespace', ['ledger', 'standing'])
def test_the_drills_rules_watch_the_cronjob_declared_beside_them(declared: Recorder, namespace: str) -> None:
    """A drill that stops running or fails raises an alert, held to the CronJob declared beside it.

    Each rule's tier, summary and playbook are held by the monitoring suite's
    gate over every rule the programs declare, this one among them
    (`tests/test_monitoring.py`, a database wired beside `apps`).
    """
    cronjob = the_one(declared, CRONJOB, namespace=namespace)
    spec = cronjob['spec']['jobTemplate']['spec']
    (group,) = the_one(declared, VMRULE, namespace=namespace)['spec']['groups']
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


@pytest.mark.parametrize('namespace', ['ledger', 'standing'])
def test_the_drill_runs_as_its_job_of_the_scheduled_job_family(declared: Recorder, namespace: str) -> None:
    """The job the family's rules read is the CronJob declared: its name, its deadline, its starting deadline."""
    row = drill_job(namespace, the_one(declared, CLUSTER, namespace=namespace)['metadata']['name'])
    cronjob = the_one(declared, CRONJOB, namespace=namespace)
    spec = cronjob['spec']
    minute, hour, day, month, weekday = spec['schedule'].split()
    ready = int(environment(container_of(drill_pod(cronjob)))['READY_TIMEOUT'])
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


def test_the_drills_resources_are_bounded(declared: Recorder) -> None:
    container = container_of(drill_pod(the_one(declared, CRONJOB, namespace='ledger')))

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
        {'server_name': ''},
        {'server_name': 'Upper-case'},
        {'server_name': 'has/slash'},
        {'server_name': 'has_underscore'},
        {'server_name': '-leading'},
        {'server_name': 'trailing-'},
        {'server_name': 'a' * 64},
        {'server_name': 'two\nlines'},
        {'extensions': (ExtensionImage('vchord', EXT_IMAGE), ExtensionImage('vchord', EXT_IMAGE_2))},
        {'extensions': (ExtensionImage('pg_cron', EXT_IMAGE), ExtensionImage('pg-cron', EXT_IMAGE_2))},
        {'managed_extensions': (ManagedExtension('vchord'), ManagedExtension('vchord', '1.1.1'))},
    ],
    ids=[
        'no size',
        'a table that is no name',
        'an extension that is no name',
        'a held label value with a newline',
        'an empty server_name',
        'an uppercase server_name',
        'a server_name with a path separator',
        'a server_name with an underscore',
        'a server_name with a leading hyphen',
        'a server_name with a trailing hyphen',
        'a server_name past 63 characters',
        'a server_name with a newline',
        'duplicate extension image names',
        'extension image names colliding after underscore sanitization',
        'duplicate managed extension names',
    ],
)
def test_what_a_database_cannot_be_is_refused_before_anything_is_declared(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _refused(**overrides)


@pytest.mark.parametrize(
    'bad_name',
    ['', 'VChord', '-vchord', 'vchord-', '_vchord', 'vchord_', 'vchord.1', 'a' * 60, 'vchord\n'],
    ids=[
        'empty',
        'uppercase',
        'leading hyphen',
        'trailing hyphen',
        'leading underscore',
        'trailing underscore',
        'dot',
        'past 59 characters',
        'newline',
    ],
)
def test_invalid_extension_image_name_is_refused(bad_name: str) -> None:
    with pytest.raises(ValueError):
        _ = ExtensionImage(bad_name, EXT_IMAGE)


@pytest.mark.parametrize(
    ('name', 'version'),
    [
        ('', None),
        ('VChord', None),
        ('1ext', None),
        ('pg cron', None),
        ("vector'", None),
        ('uuid.ossp', None),
        ('vchord\n', None),
        ('vchord', ''),
        ('vchord', ' '),
        ('vchord', '1.0 2.0'),
        ('vchord', '1.0\n'),
    ],
    ids=[
        'empty name',
        'uppercase name',
        'digit-leading name',
        'space in name',
        'quote in name',
        'dot in name',
        'newline in name',
        'empty version',
        'whitespace version',
        'space in version',
        'newline in version',
    ],
)
def test_invalid_managed_extension_is_refused(name: str, version: str | None) -> None:
    with pytest.raises(ValueError):
        _ = ManagedExtension(name, version)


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
#: fake, a case that reads one of `RECOVERIES`, any of which can be the one
#: that runs them all, and the case that stops the drill. Each checks for the
#: image, pulls it, creates the container, lays its files in, runs it and
#: removes it.
DRILL_TIMEOUT = 30
DRILLS_TIMEOUT = COMMAND_TIMEOUT + len(RECOVERIES) * DRILL_TIMEOUT
DRILLS_CASE_TIMEOUT = PULL_TIMEOUT + DRILLS_TIMEOUT + 4 * COMMAND_TIMEOUT
STOPPED_CASE_TIMEOUT = PULL_TIMEOUT + DRILL_TIMEOUT + 6 * COMMAND_TIMEOUT


@pytest.fixture(scope='module', name='drill_image')
def drill_image_fixture(declared: Recorder) -> str:
    """The image the declared drill's container names, pulled by its digest."""
    pinned_image.require_podman("the restore drill runs under its own image's `python3`")
    container = container_of(drill_pod(the_one(declared, CRONJOB, namespace='ledger')))
    return pinned_image.pulled(pinned_image.pinned(PINS[container['image']]))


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
    """The drill's runs against `RECOVERIES`: the line of each that ended, by the recovery's name, and the container's status and stderr."""

    ended: Mapping[str, tuple[str, str, str]]
    status: int
    said: str

    def of(self, recovery: str) -> Drilled:
        """The run against `recovery`, which fails the case where the container ended before the run did."""
        assert recovery in self.ended, (
            f'the container ended with status {self.status} before the drill against {recovery!r} did: {self.said}'
        )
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
    """The declared CronJob's container, run as its pod runs it, with the fake ahead of the image's `kubectl` on its path."""

    def __init__(self, declared: Recorder, image: str) -> None:
        self._image = image
        self._pod = drill_pod(the_one(declared, CRONJOB, namespace='ledger'))
        self._container = container_of(self._pod)
        self._files = {
            **config_files(declared, self._pod, self._container, namespace='ledger'),
            f'{FAKE}/kubectl': Placed(FAKE_KUBECTL, 0o755),
        }
        self._name = f'kluster-test-drill-{uuid.uuid4().hex[:12]}'

    def _create(self, *, command: list[str] | None = None, **recovered: str) -> None:
        """The container, not started, whose fake answers as `RECOVERED` and `recovered` say; `command` runs in place of the drill's."""
        given = {
            'PATH': f'{FAKE}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
            **RECOVERED,
            **recovered,
        }
        create(
            self._image,
            self._pod,
            self._container
            | {'env': [*self._container['env'], *({'name': key, 'value': value} for key, value in given.items())]},
            name=self._name,
            label=LABEL,
            files=self._files,
            command=command,
        )

    def run_against(self, recoveries: Mapping[str, Mapping[str, str]]) -> Drills:
        """The drill against each of `recoveries` in turn, each run finding what it would find in a container to itself.

        Ahead of a run, every process an earlier one left is killed and what
        the container's user owns in each directory it can write in is
        deleted; a deletion that fails ends the container. `timeout` executes
        the drill's command, as the pod's runtime does, whatever a shell makes
        of its first word. The drill's two streams go to files of the run's own
        in the pod's scratch volume, its stderr opened to append, as the fake
        opens it. A run that ended is one line of the container's output: its
        status, the two files and the recovery's name. The shell is PID 1 here
        rather than the drill, which waits for each process it starts and is
        sent no signal.
        """
        scratch = mount_path(self._container, 'scratch')
        stdout, stderr = f'{scratch}/drill.stdout', f'{scratch}/drill.stderr'
        steps = [f'writable=$(python3 -c {shlex.quote(WRITABLE)}) || exit']
        for name, recovered in recoveries.items():
            says = ' '.join(f'{key}={shlex.quote(value)}' for key, value in recovered.items())
            steps += [
                cleared('$writable'),
                f'{says} timeout -s KILL {DRILL_TIMEOUT} "$@" > {stdout} 2>> {stderr}',
                f'echo "$?" "$(base64 -w 0 {stdout})" "$(base64 -w 0 {stderr})" {shlex.quote(name)}',
            ]
        with process_sessions.removing(self._name, timeout=COMMAND_TIMEOUT):
            self._create(command=['/bin/sh', '-c', '\n'.join(steps), 'sh', *self._container['command']])
            done = process_sessions.run(['podman', 'start', '--attach', self._name], text=True, timeout=DRILLS_TIMEOUT)
        # A line cut short has no newline, and is the split's last.
        lines = [line.split(' ', 3) for line in done.stdout.split('\n')[:-1]]
        ended = {name: (status, out, errors) for status, out, errors, name in lines}
        return Drills(ended, done.returncode, done.stderr)

    def run_stopped(self) -> Drilled:
        """A run whose wait hangs, sent TERM, as the kubelet does at the Job's deadline, once the wait has started.

        The drill's command is PID 1, as it is in the pod.
        """
        with process_sessions.removing(self._name, timeout=COMMAND_TIMEOUT):
            self._create(FAKE_WAIT_HANG='1')
            with process_sessions.started(
                ['podman', 'start', '--attach', self._name],
                stdout=process_sessions.PIPE,
                stderr=process_sessions.PIPE,
                text=True,
            ) as running:
                assert running.stdout is not None and running.stderr is not None
                said = ''
                for line in running.stderr:
                    said += line
                    if line.startswith(CALL) and json.loads(line.removeprefix(CALL))[0] == 'wait':
                        _ = podman('kill', '--signal=TERM', self._name)
                return Drilled.read(running.wait(timeout=COMMAND_TIMEOUT), running.stdout.read(), said)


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


@pytest.mark.timeout(STOPPED_CASE_TIMEOUT)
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

#: The policy's types, and the CRDs the server validates against.
ADMISSION_POLICY = 'kubernetes:admissionregistration.k8s.io/v1:ValidatingAdmissionPolicy'
ADMISSION_BINDING = 'kubernetes:admissionregistration.k8s.io/v1:ValidatingAdmissionPolicyBinding'
CLUSTER_DEFINITION = 'clusters.postgresql.cnpg.io'
DATABASE_DEFINITION = 'databases.postgresql.cnpg.io'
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
        running.defined(definition(DATABASE_DEFINITION))
        namespaces = {'ledger', 'pair', 'extended', BARE}
        for namespace in sorted(namespaces):
            _ = running.must('create', 'namespace', namespace)
        for parameters in of_type_labelled(declared, CONFIG_MAP, DRILL_ADMISSION_LABEL):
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
        _ = waiting.until(
            lambda: refused(running.created(stray, drill_account(declared, 'ledger'))),
            'the policy judges',
            within=READY_TIMEOUT,
        )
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
@pytest.mark.parametrize(
    ('namespace', 'database'), [('ledger', None), ('pair', 'alpha'), ('pair', 'beta'), ('extended', None)]
)
def test_a_drill_is_admitted_to_create_the_cluster_its_manifest_names(
    declared: Recorder, apiserver: ApiServer, namespace: str, database: str | None
) -> None:
    """The manifest the drill applies, by the account it runs as: alone in its namespace, beside another database, and carrying extensions and server_name."""
    done = apiserver.created(
        drill_manifest(declared, namespace, database), drill_account(declared, namespace, database)
    )

    assert done.returncode == 0, done.stderr


@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_declared_cnpg_database_satisfies_its_crd_schema(declared: Recorder, apiserver: ApiServer) -> None:
    """The declarative `Database` emitted for `managed_extensions` is accepted by the real API server against CNPG's CRD."""
    done = apiserver.created(
        typed('postgresql.cnpg.io/v1', 'Database', the_one(declared, DATABASE, namespace='extended')), ADMIN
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
