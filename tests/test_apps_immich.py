"""immich, declared against mocks.

Every row here is the test's own: a route held while the legacy VPS keeps its
name, direct on `internet` and rewritten at home, under a name no census row
carries, with a single sign-on client under the route's name that
authenticates at the token endpoint by a method the census's immich row does
not use. The pins and the ported ciphertexts are the test's own too. So what is
held is how what a component is handed decides what it declares, never what
the census or the pins happen to say.

Literals written here are the upstream projects' contracts: the environment
the server reads its settings and its peers from and the keys of its
configuration file (immich's `config.repository.ts`, `config.dto.ts` and
`utils/config.ts` at v4.0.1), its mobile app's redirect scheme, the cache
folder the machine-learning image sets (`MACHINE_LEARNING_CACHE_FOLDER` in its
`Dockerfile`), Valkey's command line, CloudNativePG's fields and its `-app`
Secret, the library VectorChord asks to be preloaded, CloudNativePG's
`ImageVolume` extension mount and `Database` resource, Kubernetes' Pod
Security label, and the Gateway API's spellings.
"""

from __future__ import annotations

import dataclasses
import json
import re
import shlex
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pod_containers
import process_sessions
import pulumi
import pytest
import pytest_asyncio
from apps_immich import (
    CLIENT,
    CONFIG_DATA,
    DATABASE_IMAGE,
    DRILL_IMAGE,
    EXPORTER_IMAGE,
    ISSUER,
    ML_IMAGE,
    REDIS_DATA,
    REDIS_IMAGE,
    ROUTE,
    SERVER_IMAGE,
    VCHORD_IMAGE,
    arguments,
)
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import AUTONAME_SUFFIX, Autonaming, Recorder, declaring, run_with
from pinned_image import (
    COMMAND_TIMEOUT,
    CONTAINER_TIMEOUT,
    LARGE_PULL_TIMEOUT,
    PULL_TIMEOUT,
    pinned,
    pulled,
    require_podman,
)
from rendered_pods import SecretKey

from kluster import conventions
from kluster.components.apps import exim
from kluster.components.apps import immich as immich_app
from kluster.components.apps.immich import Immich
from kluster.components.gpu import GPU_RESOURCE
from kluster.lib.k8s import POD_SECURITY_ENFORCE_LABEL, PodSecurity

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
SERVICE = 'kubernetes:core/v1:Service'
DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
CRONJOB = 'kubernetes:batch/v1:CronJob'
CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'
NAMESPACE = 'kubernetes:core/v1:Namespace'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
VOLUME = 'kubernetes:core/v1:PersistentVolume'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
SEALED = 'crds:bitnami.com/v1alpha1:SealedSecret'
CLUSTER = 'crds:postgresql.cnpg.io/v1:Cluster'
DATABASE = 'crds:postgresql.cnpg.io/v1:Database'

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_immich`.
LABEL = f'kluster-test={Path(__file__).stem}'


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """immich, as the `apps` program declares it."""
    monitor = await run_with(Autonaming(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        _ = Immich('immich', **arguments())
    return monitor


def in_namespace(monitor: Recorder, typ: str) -> list[dict[str, Any]]:
    return [it.inputs for it in monitor.of_type(typ) if it.inputs['metadata'].get('namespace') == immich_app.NAMESPACE]


def named(monitor: Recorder, typ: str, name: str) -> dict[str, Any]:
    (found,) = [it for it in in_namespace(monitor, typ) if it['metadata'].get('name') == name]
    return found


def pod_of(monitor: Recorder, deployment: str) -> dict[str, Any]:
    return named(monitor, DEPLOYMENT, deployment)['spec']['template']


def every_pod(monitor: Recorder) -> list[dict[str, Any]]:
    """The pods the component states itself: its Deployments'."""
    return [it['spec']['template'] for it in in_namespace(monitor, DEPLOYMENT)]


def only(pod: dict[str, Any], name: str | None = None) -> dict[str, Any]:
    """The pod's one container, or the one of its containers named `name`."""
    (container,) = [it for it in pod['spec']['containers'] if name is None or it['name'] == name]
    return container


def environment(container: dict[str, Any]) -> dict[str, Any]:
    """Each variable a container states, by name: its value, or the source it is read from."""
    return {it['name']: it.get('value', it.get('valueFrom')) for it in container['env']}


def waited_for(pod: dict[str, Any]) -> set[tuple[str, str]]:
    """The host and the port each of the pod's waits dials: the last two arguments of `nc`."""
    commands = [it['command'] for it in pod['spec'].get('initContainers', [])]
    return {(command[-2], command[-1]) for command in commands if 'nc' in command}


def mounts(pod: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Each volume the pod's one container mounts, by the path it is mounted at, with the mount itself."""
    volumes = {volume['name']: volume for volume in pod['spec']['volumes']}
    return {
        mount['mountPath']: {'volume': volumes[mount['name']], 'mount': mount} for mount in only(pod)['volumeMounts']
    }


def nas_volume(monitor: Recorder, claim_name: str) -> dict[str, Any]:
    (volume,) = [
        it.inputs
        for it in monitor.of_type(VOLUME)
        if it.inputs['spec']['claimRef'] == {'namespace': immich_app.NAMESPACE, 'name': claim_name}
    ]
    return volume


def server(monitor: Recorder) -> dict[str, Any]:
    return pod_of(monitor, immich_app.SERVER_SERVICE)


def server_env(monitor: Recorder) -> dict[str, Any]:
    return environment(only(server(monitor)))


def served_by(service: dict[str, Any], pod: dict[str, Any]) -> int:
    """The port a Service forwards to a pod it selects, refused unless it selects it and the pod listens there."""
    assert service['spec']['selector'].items() <= pod['metadata']['labels'].items()
    (port,) = service['spec']['ports']
    listening = {it['name']: int(it['containerPort']) for each in pod['spec']['containers'] for it in each['ports']}
    assert listening[port['targetPort']] == int(port['port'])
    return int(port['port'])


def config_map(monitor: Recorder) -> dict[str, Any]:
    """The immutable ConfigMap the server's configuration volume names."""
    path = Path(server_env(monitor)['IMMICH_CONFIG_FILE'])
    mounted = mounts(server(monitor))[str(path.parent)]['volume']['configMap']['name']
    (found,) = [
        it.inputs
        for it in monitor.of_type(CONFIG_MAP)
        if 'name' not in it.inputs['metadata'] and f'{it.name}-{AUTONAME_SUFFIX}' == mounted
    ]
    return found


def raw_configuration(monitor: Recorder) -> str:
    """The raw JSON text of `IMMICH_CONFIG_FILE` in the server's ConfigMap."""
    path = Path(server_env(monitor)['IMMICH_CONFIG_FILE'])
    text: str = config_map(monitor)['data'][path.name]
    return text


def configuration(monitor: Recorder) -> dict[str, Any]:
    """The parsed file the server reads as `IMMICH_CONFIG_FILE`."""
    loaded: dict[str, Any] = json.loads(raw_configuration(monitor))
    return loaded


# -- the pods --------------------------------------------------------------------


def test_every_pod_runs_as_a_numeric_user_that_is_not_root_and_escalates_nothing(declared: Recorder) -> None:
    """None of the images names a numeric user, and `restricted`, which the namespace is held to, refuses a pod that states none."""
    (namespace,) = [it.inputs for it in declared.of_type(NAMESPACE)]

    assert namespace['metadata']['name'] == immich_app.NAMESPACE
    assert namespace['metadata']['labels'][POD_SECURITY_ENFORCE_LABEL] == PodSecurity.RESTRICTED
    for pod in every_pod(declared):
        context = pod['spec']['securityContext']
        assert context['runAsNonRoot'] is True
        # The mock hands numbers back as floats, so the user is held to a whole one.
        assert context['runAsUser'] == int(context['runAsUser']) > 0
        assert context['seccompProfile'] == {'type': 'RuntimeDefault'}
        for each in [*pod['spec'].get('initContainers', []), *pod['spec']['containers']]:
            assert each['securityContext']['allowPrivilegeEscalation'] is False, each['name']
            assert each['securityContext']['capabilities'] == {'drop': ['ALL']}, each['name']


def test_each_workload_runs_the_pin_it_is_handed(declared: Recorder) -> None:
    (cluster,) = in_namespace(declared, CLUSTER)
    (drill,) = in_namespace(declared, CRONJOB)
    drill_pod = drill['spec']['jobTemplate']['spec']['template']

    assert only(server(declared))['image'] == str(SERVER_IMAGE)
    assert only(pod_of(declared, immich_app.ML_SERVICE))['image'] == str(ML_IMAGE)
    assert only(pod_of(declared, immich_app.REDIS_SERVICE), 'redis')['image'] == str(REDIS_IMAGE)
    assert only(pod_of(declared, immich_app.REDIS_SERVICE), 'exporter')['image'] == str(EXPORTER_IMAGE)
    assert cluster['spec']['imageName'] == str(DATABASE_IMAGE)
    assert only(drill_pod)['image'] == str(DRILL_IMAGE)


def test_each_probe_asks_a_port_the_container_listens_on(declared: Recorder) -> None:
    containers = [
        each for it in in_namespace(declared, DEPLOYMENT) for each in it['spec']['template']['spec']['containers']
    ]
    for container in containers:
        listening = {it['name'] for it in container['ports']}
        probes = [container[it] for it in ('startupProbe', 'readinessProbe', 'livenessProbe') if it in container]
        assert probes, container['name']
        for probe in probes:
            action = probe.get('httpGet') or probe['tcpSocket']
            assert action['port'] in listening, container['name']


def test_the_server_and_the_machine_learning_service_are_each_given_one_gpu(declared: Recorder) -> None:
    for deployment in (immich_app.SERVER_SERVICE, immich_app.ML_SERVICE):
        resources = only(pod_of(declared, deployment))['resources']
        assert resources['requests'][GPU_RESOURCE] == resources['limits'][GPU_RESOURCE], deployment
        assert int(resources['limits'][GPU_RESOURCE]) == 1, deployment


def test_each_pod_that_requests_the_gpu_is_held_where_the_device_keeps_it(declared: Recorder) -> None:
    """The request keeps it to the node offering the device, so it outranks free pods there."""
    requesting = [
        pod
        for pod in every_pod(declared)
        if any(GPU_RESOURCE in container['resources'].get('requests', {}) for container in pod['spec']['containers'])
    ]

    assert requesting
    for pod in requesting:
        assert pod['spec']['priorityClassName'] == conventions.HELD_PRIORITY_CLASS


# -- the server's peers --------------------------------------------------------------


def owner_and_database(monitor: Recorder) -> tuple[str, str]:
    """The owner and the database the declared cluster's bootstrap names, whichever way it bootstraps."""
    (cluster,) = in_namespace(monitor, CLUSTER)
    (bootstrap,) = cluster['spec']['bootstrap'].values()
    return bootstrap['owner'], bootstrap['database']


def test_the_server_reaches_the_database_as_its_owner_at_the_read_write_service(declared: Recorder) -> None:
    """CloudNativePG serves a cluster's primary at `<cluster>-rw` and keeps the owner's credential in `<cluster>-app`."""
    (cluster,) = in_namespace(declared, CLUSTER)
    name = cluster['metadata']['name']
    owner, database = owner_and_database(declared)
    env = server_env(declared)

    assert env['DB_HOSTNAME'] == f'{name}-rw'
    assert env['DB_DATABASE_NAME'] == database
    assert env['DB_USERNAME'] == {'secretKeyRef': {'name': f'{name}-app', 'key': 'username'}}
    assert env['DB_PASSWORD'] == {'secretKeyRef': {'name': f'{name}-app', 'key': 'password'}}
    assert owner == database


def test_the_server_reaches_redis_with_the_password_redis_requires(declared: Recorder) -> None:
    """The password both read is the ported ciphertext's, which opens in the namespace under the name they read."""
    env = server_env(declared)
    redis_pod = pod_of(declared, immich_app.REDIS_SERVICE)
    redis = only(redis_pod, 'redis')
    service = named(declared, SERVICE, env['REDIS_HOSTNAME'])
    secret = env['REDIS_PASSWORD']['secretKeyRef']
    sealed = named(declared, SEALED, secret['name'])

    assert int(env['REDIS_PORT']) == served_by(service, redis_pod)
    assert 'command' not in redis
    assert environment(redis)['REDIS_PASSWORD'] == env['REDIS_PASSWORD']
    assert redis['args'][redis['args'].index('--requirepass') + 1] == '$(REDIS_PASSWORD)'
    assert sealed['spec']['encryptedData'] == {secret['key']: REDIS_DATA[secret['key']]}


def test_the_server_starts_after_the_database_and_the_redis_it_dials(declared: Recorder) -> None:
    """It exits at its start without either."""
    env = server_env(declared)

    assert waited_for(server(declared)) == {
        (env['DB_HOSTNAME'], env['DB_PORT']),
        (env['REDIS_HOSTNAME'], env['REDIS_PORT']),
    }


def test_what_dials_redis_is_declared_behind_the_deployment_its_service_selects(declared: Recorder) -> None:
    """An apply that rolls the server beside its queue store rolls the queue store first."""
    selector = named(declared, SERVICE, server_env(declared)['REDIS_HOSTNAME'])['spec']['selector']
    (redis,) = [
        it.name
        for it in declared.of_type(DEPLOYMENT)
        if selector.items() <= it.inputs['spec']['template']['metadata']['labels'].items()
    ]

    behind = declared.depends_on('immich-server', DEPLOYMENT)
    assert [urn for urn in behind if urn.endswith(f'{DEPLOYMENT}::{redis}')], behind


def test_redis_keeps_nothing_across_a_restart(declared: Recorder) -> None:
    """A lost queue re-runs, so Valkey writes no snapshot and no append-only file, on no claim, under its own entrypoint."""
    pod = pod_of(declared, immich_app.REDIS_SERVICE)
    redis = only(pod, 'redis')
    args = redis['args']

    assert 'command' not in redis
    assert args[args.index('--save') + 1] == ''
    assert args[args.index('--appendonly') + 1] == 'no'
    assert all('emptyDir' in it for it in pod['spec']['volumes'])


def test_the_exporter_reads_the_redis_beside_it_with_its_password(declared: Recorder) -> None:
    pod = pod_of(declared, immich_app.REDIS_SERVICE)
    redis, exporter = only(pod, 'redis'), only(pod, 'exporter')
    address = re.fullmatch(r'redis://localhost:(?P<port>\d+)', environment(exporter)['REDIS_ADDR'])
    assert address is not None

    assert int(address['port']) in {int(it['containerPort']) for it in redis['ports']}
    assert environment(exporter)['REDIS_PASSWORD'] == environment(redis)['REDIS_PASSWORD']


def test_the_server_reaches_the_machine_learning_service_by_its_service(declared: Recorder) -> None:
    """`IMMICH_CONFIG_MACHINE_LEARNING_URLS` replaces the deprecated `IMMICH_MACHINE_LEARNING_URL`."""
    env = server_env(declared)
    assert 'IMMICH_MACHINE_LEARNING_URL' not in env
    url = re.fullmatch(r'http://(?P<host>[^:/]+):(?P<port>\d+)', env['IMMICH_CONFIG_MACHINE_LEARNING_URLS'])
    assert url is not None
    service = named(declared, SERVICE, url['host'])

    assert int(url['port']) == served_by(service, pod_of(declared, immich_app.ML_SERVICE))


# -- the storage -----------------------------------------------------------------


def test_the_namespace_backs_up_by_the_families_its_census_row_names(declared: Recorder) -> None:
    """A family the row names has its writer key sealed into the namespace, and one it does not name has none to write with."""
    families = conventions.BACKED_NAMESPACES[immich_app.NAMESPACE]

    assert (in_namespace(declared, SOURCE) != []) == (conventions.BackupFamily.VOLSYNC in families)
    assert (in_namespace(declared, CLUSTER) != []) == (conventions.BackupFamily.BARMAN in families)


def test_the_library_is_the_exports_media_root_writable_where_the_server_is_told_it_is(declared: Recorder) -> None:
    """Every path the database records is under the media root, which the server is told and the library is mounted at."""
    pod = server(declared)
    library = mounts(pod)[server_env(declared)['IMMICH_MEDIA_LOCATION']]
    volume = nas_volume(declared, library['volume']['persistentVolumeClaim']['claimName'])

    assert not library['mount'].get('readOnly', False)
    assert volume['spec']['nfs']['path'] == f'{conventions.NAS_EXPORT}/{immich_app.LIBRARY}'
    assert volume['spec']['accessModes'] == ['ReadWriteMany']


def test_the_models_are_on_a_node_claim_where_the_image_keeps_them(declared: Recorder) -> None:
    """The image's cache folder is `/cache`, and the claim is mounted there and named for it in the environment."""
    pod = pod_of(declared, immich_app.ML_SERVICE)
    cache = mounts(pod)['/cache']['volume']['persistentVolumeClaim']['claimName']
    nas = {it.inputs['spec']['claimRef']['name'] for it in declared.of_type(VOLUME)}

    assert cache in {it['metadata']['name'] for it in in_namespace(declared, CLAIM)} - nas
    assert environment(only(pod))['MACHINE_LEARNING_CACHE_FOLDER'] == '/cache'


def test_the_server_mounts_an_unbacked_local_cache_claim_with_shared_disk_constraints(declared: Recorder) -> None:
    """The server mounts a writable unbacked `local` claim at `/cache` and carries its shared-disk blockio annotation and held priority."""
    pod = server(declared)
    cache = mounts(pod)['/cache']
    claim_name = cache['volume']['persistentVolumeClaim']['claimName']
    claim_obj = named(declared, CLAIM, claim_name)
    nas = {it.inputs['spec']['claimRef']['name'] for it in declared.of_type(VOLUME)}
    backed = {it['spec']['sourcePVC'] for it in in_namespace(declared, SOURCE)}

    assert not cache['mount'].get('readOnly', False)
    assert claim_name not in nas
    assert claim_name not in backed
    assert claim_obj['spec']['storageClassName'] == conventions.SC_LOCAL
    assert pod['metadata']['annotations'][conventions.BLOCKIO_POD_ANNOTATION] == conventions.ETCD_DISK_WRITER.name
    assert pod['spec']['priorityClassName'] == conventions.HELD_PRIORITY_CLASS


# -- the database ------------------------------------------------------------------


def test_the_instance_preloads_vectorchord_mounts_its_image_and_archives_under_a_distinct_server_name(
    declared: Recorder,
) -> None:
    """VectorChord's library is preloaded alone, its `ImageVolume` is mounted, and Barman archives and recovers under a server name distinct from the `Cluster`'s."""
    (cluster,) = in_namespace(declared, CLUSTER)
    pg = cluster['spec']['postgresql']
    (archiver,) = [plugin for plugin in cluster['spec']['plugins'] if plugin.get('isWALArchiver')]
    (recovery_source,) = cluster['spec']['externalClusters']

    assert pg['shared_preload_libraries'] == ['vchord']
    assert pg['extensions'] == [{'name': 'vchord', 'image': {'reference': str(VCHORD_IMAGE)}}]
    assert archiver['parameters']['serverName'] != cluster['metadata']['name']
    assert recovery_source['plugin']['parameters']['serverName'] == archiver['parameters']['serverName']


def test_the_database_resource_declares_all_extensions_in_dependency_order(declared: Recorder) -> None:
    """CNPG reconciles extensions sequentially, so `vector` precedes `vchord` and `cube` precedes `earthdistance`."""
    (cluster,) = in_namespace(declared, CLUSTER)
    (db,) = in_namespace(declared, DATABASE)
    owner, dbname = owner_and_database(declared)
    extensions = db['spec']['extensions']
    names = [ext['name'] for ext in extensions]
    by_name = {ext['name']: ext for ext in extensions}

    assert db['spec']['cluster'] == {'name': cluster['metadata']['name']}
    assert db['spec']['name'] == dbname
    assert db['spec']['owner'] == owner
    assert db['spec']['ensure'] == 'present'
    assert db['spec']['databaseReclaimPolicy'] == 'retain'
    assert names.index('vector') < names.index('vchord')
    assert names.index('cube') < names.index('earthdistance')
    assert set(names) == {'vector', 'vchord', 'cube', 'earthdistance', 'pg_trgm', 'unaccent', 'uuid-ossp'}
    assert all(ext['ensure'] == 'present' for ext in extensions)
    assert by_name['vchord']['version'] == VCHORD_IMAGE.tag.partition('-')[0]
    assert all('version' not in ext for name, ext in by_name.items() if name != 'vchord')


# -- the configuration ---------------------------------------------------------------


def test_the_server_reads_configuration_from_an_immutable_configmap_and_client_secret_from_sealed_secret(
    declared: Recorder,
) -> None:
    """Non-secret configuration lives in an immutable ConfigMap; the client secret comes from the untemplated SealedSecret via `IMMICH_CONFIG_OAUTH_CLIENT_SECRET`."""
    env = server_env(declared)
    path = Path(env['IMMICH_CONFIG_FILE'])
    mount = mounts(server(declared))[str(path.parent)]
    cm = config_map(declared)
    secret_ref = env['IMMICH_CONFIG_OAUTH_CLIENT_SECRET']['secretKeyRef']
    sealed = named(declared, SEALED, secret_ref['name'])
    deployment = named(declared, DEPLOYMENT, immich_app.SERVER_SERVICE)

    assert mount['mount']['readOnly'] is True
    assert cm['immutable'] is True
    assert 'clientSecret' not in configuration(declared)['oauth']
    assert sealed['spec']['encryptedData'] == {secret_ref['key']: CONFIG_DATA[secret_ref['key']]}
    assert sealed['spec'].get('template', {}).get('data') is None
    assert deployment['metadata']['annotations']['reloader.stakater.com/auto'] == 'true'


def test_the_storage_template_reaches_the_server_with_its_braces(declared: Recorder) -> None:
    """immich's storage template keeps its double braces intact in the rendered JSON."""
    template = configuration(declared)['storageTemplate']['template']

    assert re.search(r'\{\{y\}\}', template)


def test_the_external_address_is_the_clients_host_over_https(declared: Recorder) -> None:
    """The portal sends a browser back to the client's host, so the links immich writes name the same address."""
    assert configuration(declared)['server']['externalDomain'] == f'https://{CLIENT.host}.{CLIENT.zone}'


def test_mail_goes_to_the_relay_in_the_clear_from_the_one_pod_it_admits(declared: Recorder) -> None:
    """The relay serves no certificate, and admits a pod of another namespace by its label alone."""
    transport = configuration(declared)['notifications']['smtp']['transport']
    sender = conventions.MAIL_SENDER_LABEL.items()

    assert (transport['host'], transport['port']) == (exim.HOST, exim.PORT)
    assert transport['secure'] is False
    assert transport['ignoreCert'] is False
    assert sender <= server(declared)['metadata']['labels'].items()
    for pod in every_pod(declared):
        labels = pod['metadata'].get('labels', {}).items()
        if not immich_app.SERVER_LABELS.items() <= labels:
            assert not sender <= labels


def test_sign_in_is_the_portals_alone_as_the_client_asks_for_it(declared: Recorder) -> None:
    """Both password login and local passkeys are disabled so authentication stays on the portal alone."""
    config = configuration(declared)
    oauth = config['oauth']

    assert oauth['enabled'] is True
    assert oauth['issuerUrl'] == ISSUER.url
    assert oauth['scope'].split() == [scope.value for scope in CLIENT.scopes]
    assert oauth['tokenEndpointAuthMethod'] == CLIENT.token_endpoint_auth.value
    assert config['passwordLogin']['enabled'] is False
    assert config['passkey']['enabled'] is False


# -- the exposure ------------------------------------------------------------------


def test_the_route_attaches_at_each_gateway_its_row_sets_and_reaches_the_server_ungated(declared: Recorder) -> None:
    """immich signs its users in itself, so neither route asks the portal, and each forwards to the server's port."""
    routes = in_namespace(declared, HTTP_ROUTE)
    service = named(declared, SERVICE, immich_app.SERVER_SERVICE)
    port = served_by(service, server(declared))

    assert sorted(ref['name'] for route in routes for ref in route['spec']['parentRefs']) == sorted(
        [conventions.GATEWAY_INTERNET, conventions.GATEWAY_LAN]
    )
    for route in routes:
        (rule,) = route['spec']['rules']
        assert route['spec']['hostnames'] == [f'{ROUTE.host}.{conventions.ZONE_PRIMARY}']
        assert [it for it in rule['filters'] if it['type'] == 'ExternalAuth'] == []
        assert rule['backendRefs'] == [{'name': service['metadata']['name'], 'port': port}]


# -- the server configuration schema on the pinned server image --------------------

#: Node script run inside the pinned `immich-server` image to validate every
#: rendered config key against `configFields`, verify `getConfigEnvName` for
#: the declared `IMMICH_CONFIG_*` env vars, and resolve the merged config
#: through immich's own `getResolvedConfig` and `AdminConfigDto.schema`.
_SERVER_CONFIG_CHECK = r"""
import { readFileSync } from 'node:fs';
import { AdminConfigDto, configFields } from '/usr/src/app/server/dist/dtos/config.dto.js';
import { clearConfigCache, getConfigEnvName, getResolvedConfig } from '/usr/src/app/server/dist/utils/config.js';

const { configText, configEnv } = JSON.parse(readFileSync(0, 'utf8'));
const fileConfig = JSON.parse(configText);

const fieldsByKey = new Map(configFields.map((field) => [field.key, field.schema]));
const envNames = new Set(configFields.map((field) => getConfigEnvName(field.key)));
const errors = [];

for (const required of ['oauth.clientSecret', 'machineLearning.urls', 'passkey.enabled']) {
  if (!fieldsByKey.has(required)) {
    errors.push(`missing expected field in configFields: ${required}`);
  }
}

const walk = (node, prefix) => {
  for (const [key, value] of Object.entries(node)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
      walk(value, path);
    } else {
      const schema = fieldsByKey.get(path);
      if (!schema) {
        errors.push(`unknown config key: ${path}`);
      } else {
        const parsed = schema.safeParse(value);
        if (!parsed.success) {
          errors.push(`invalid value for ${path}: ${JSON.stringify(parsed.error.issues)}`);
        }
      }
    }
  }
};
walk(fileConfig, '');

for (const expectedField of ['oauth.clientSecret', 'machineLearning.urls']) {
  const envName = getConfigEnvName(expectedField);
  if (!(envName in configEnv)) {
    errors.push(`server env missing ${envName} (for ${expectedField})`);
  }
}
for (const envName of Object.keys(configEnv)) {
  if (!envNames.has(envName)) {
    errors.push(`unknown config env variable: ${envName}`);
  }
}

const warnings = [];
const loggerErrors = [];
clearConfigCache();
const { config } = await getResolvedConfig(
  {
    configRepo: { getEnv: () => ({ configFile: '/config/immich-config.json', configOverrides: configEnv }) },
    metadataRepo: { get: async () => ({}), readFile: async () => configText },
    logger: {
      warn: (...args) => warnings.push(args.join(' ')),
      error: (...args) => loggerErrors.push(args.join(' ')),
    },
  },
  { withCache: false },
);

if (warnings.length > 0) errors.push(`warnings: ${warnings.join('; ')}`);
if (loggerErrors.length > 0) errors.push(`logger errors: ${loggerErrors.join('; ')}`);

const full = AdminConfigDto.schema.safeParse(config);
if (!full.success) {
  errors.push(`AdminConfigDto validation failed: ${JSON.stringify(full.error.issues)}`);
}
if (config.oauth.clientSecret !== configEnv[getConfigEnvName('oauth.clientSecret')]) {
  errors.push('resolved oauth.clientSecret does not match env override');
}
if (config.passkey.enabled !== false) {
  errors.push(`expected passkey.enabled === false, got ${config.passkey.enabled}`);
}
if (config.passwordLogin.enabled !== false) {
  errors.push(`expected passwordLogin.enabled === false, got ${config.passwordLogin.enabled}`);
}
const expectedMlUrl = configEnv[getConfigEnvName('machineLearning.urls')];
if (!Array.isArray(config.machineLearning.urls) || config.machineLearning.urls.length !== 1 || config.machineLearning.urls[0] !== expectedMlUrl) {
  errors.push(`unexpected machineLearning.urls: ${JSON.stringify(config.machineLearning.urls)}`);
}

if (errors.length > 0) {
  console.error(errors.join('\n'));
  process.exit(1);
}
console.log('valid');
"""


@pytest.mark.timeout(LARGE_PULL_TIMEOUT + 3 * COMMAND_TIMEOUT)
def test_the_declared_configuration_and_config_env_vars_match_the_pinned_server_schema(declared: Recorder) -> None:
    """Every key in `immich-config.json` and every `IMMICH_CONFIG_*` env var validates against the pinned `immich-server` schema."""
    require_podman('the server configuration schema is checked against the pinned immich-server image')
    # The server image's download is over half a gigabyte.
    reference = pulled(pinned('immich-server'), timeout=LARGE_PULL_TIMEOUT)
    env = server_env(declared)
    config_env: dict[str, str] = {}
    for name, value in env.items():
        if name.startswith('IMMICH_CONFIG_') and name != 'IMMICH_CONFIG_FILE':
            config_env[name] = value if isinstance(value, str) else 'test-oauth-client-secret'
    payload = json.dumps({'configText': raw_configuration(declared), 'configEnv': config_env}).encode()
    container = f'kluster-test-immich-config-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(container, timeout=COMMAND_TIMEOUT):
        done = process_sessions.run(
            [
                'podman', 'run', '--rm', '--network=none', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}',
                process_sessions.LOG_TO_FILE, f'--name={container}', '--interactive',
                '--entrypoint=node', reference, '--input-type=module', '-e', _SERVER_CONFIG_CHECK,
            ],
            input=payload,
            timeout=COMMAND_TIMEOUT,
        )  # fmt: skip
    output = (done.stdout + done.stderr).decode(errors='replace')

    assert done.returncode == 0, output
    assert output.strip() == 'valid', output


# -- the queue store on its pinned Valkey image ------------------------------------


@pytest.mark.timeout(PULL_TIMEOUT + 3 * COMMAND_TIMEOUT)
def test_the_pinned_valkey_boots_non_root_read_only_with_declared_args_and_answers_ping(declared: Recorder) -> None:
    """The pinned Valkey image starts under the declared pod security context and args and enforces the password."""
    require_podman('the queue store pod spec is run against the pinned Valkey image')
    reference = pulled(pinned('immich-redis'))
    redis_pod = pod_of(declared, immich_app.REDIS_SERVICE)
    redis = only(redis_pod, 'redis')
    password = 'test-valkey-password'
    expanded_args = [arg.replace('$(REDIS_PASSWORD)', password) for arg in redis['args']]
    container_spec = {**redis, 'args': expanded_args}
    container = f'kluster-test-immich-valkey-{uuid.uuid4().hex[:12]}'
    secret_key = SecretKey(immich_app.REDIS.name, immich_app.REDIS.keys[0])

    with process_sessions.removing(container, timeout=COMMAND_TIMEOUT):
        pod_containers.create(
            reference,
            redis_pod,
            container_spec,
            name=container,
            label=LABEL,
            secrets={secret_key: password},
        )
        started = process_sessions.run(['podman', 'start', container], timeout=COMMAND_TIMEOUT)
        assert started.returncode == 0, (started.stdout + started.stderr).decode(errors='replace')

        seen: list[str] = []
        ready = False
        with process_sessions.started(
            ['podman', 'logs', '--follow', container],
            stdout=process_sessions.PIPE,
            stderr=process_sessions.STDOUT,
        ) as logs:
            assert logs.stdout is not None
            for raw in logs.stdout:
                line = raw.decode(errors='replace')
                seen.append(line)
                if 'Ready to accept connections' in line:
                    ready = True
                    break
        assert ready, ''.join(seen)

        pid1 = process_sessions.run(
            ['podman', 'exec', container, 'cat', '/proc/1/comm'], timeout=COMMAND_TIMEOUT, check=True
        )
        assert pid1.stdout.decode().strip() == 'tini'

        ping = process_sessions.run(
            ['podman', 'exec', container, 'valkey-cli', '-a', password, '--no-auth-warning', 'PING'],
            timeout=COMMAND_TIMEOUT,
        )
        assert ping.returncode == 0, (ping.stdout + ping.stderr).decode(errors='replace')
        assert ping.stdout.decode().strip() == 'PONG'

        noauth = process_sessions.run(
            ['podman', 'exec', container, 'valkey-cli', 'PING'],
            timeout=COMMAND_TIMEOUT,
        )
        assert 'NOAUTH' in (noauth.stdout + noauth.stderr).decode(errors='replace')

        appendonly = process_sessions.run(
            [
                'podman',
                'exec',
                container,
                'valkey-cli',
                '-a',
                password,
                '--no-auth-warning',
                'CONFIG',
                'GET',
                'appendonly',
            ],
            timeout=COMMAND_TIMEOUT,
            check=True,
        )
        assert appendonly.stdout.decode().splitlines() == ['appendonly', 'no']

        save = process_sessions.run(
            [
                'podman',
                'exec',
                container,
                'valkey-cli',
                '-a',
                password,
                '--no-auth-warning',
                'CONFIG',
                'GET',
                'save',
            ],
            timeout=COMMAND_TIMEOUT,
            check=True,
        )
        assert save.stdout.decode().splitlines() == ['save', '']


# -- the database on its pinned operand ---------------------------------------------

#: Why these cases need podman.
WHY = "the database's declared extensions are run on the operand and extension images it is pinned to"

#: The bound on each case that runs the operand: pulling the operand and
#: extension images, plus running the container that makes a database and
#: executes the declared extensions and server statements in it. A stop-loss,
#: which nothing asserts on.
OPERAND_CASE_TIMEOUT = 2 * PULL_TIMEOUT + 2 * COMMAND_TIMEOUT

#: The client rules of the `pg_hba.conf` CloudNativePG generates for every
#: instance (its documentation, `postgresql_conf.md`, "The `pg_hba` section"),
#: less the certificate rules: a local connection as the user the operating
#: system names, and any other with a password.
CNPG_PG_HBA = 'local all all peer\nhost all all all scram-sha-256\n'

#: The owner's password the stand-in database is made with.
PASSWORD = 'stub-owner-password'

#: What immich v4.0.1 runs as the owner at its start that creates an
#: extension, in order: its database service's creation of the vector extension
#: it finds, VectorChord, whose failure it logs as fatal and stops on
#: (`database.service.ts`, `database.repository.ts`), then its first
#: migration's (`1744910873969-InitialMigration.ts`).
BOOT_EXTENSIONS = (
    'CREATE EXTENSION IF NOT EXISTS vchord CASCADE',
    'CREATE EXTENSION IF NOT EXISTS "uuid-ossp"',
    'CREATE EXTENSION IF NOT EXISTS "unaccent"',
    'CREATE EXTENSION IF NOT EXISTS "cube"',
    'CREATE EXTENSION IF NOT EXISTS "earthdistance"',
    'CREATE EXTENSION IF NOT EXISTS "pg_trgm"',
    'CREATE EXTENSION IF NOT EXISTS vchord CASCADE',
)


def _extension_sql(ext: Mapping[str, Any]) -> str:
    """The SQL CNPG executes for one `Database.spec.extensions` entry (`ensure: present`)."""
    sql = f'CREATE EXTENSION IF NOT EXISTS "{ext["name"]}"'
    if 'version' in ext:
        sql += f" VERSION '{ext['version']}'"
    return f'{sql};'


def boot_on_an_empty_database(monitor: Recorder) -> str:
    """A script that makes the declared database empty, reconciles the declared `Database` extensions as superuser, then runs the server's statements as owner.

    The instance preloads the declared libraries, mounts the declared
    `ImageVolume` extensions under CloudNativePG's `/extensions/<name>` layout
    and client rules, and the owner connects over TCP with its password as the
    server does. The script stops at the first statement that fails.
    """
    (cluster,) = in_namespace(monitor, CLUSTER)
    (database_crd,) = in_namespace(monitor, DATABASE)
    owner, name = owner_and_database(monitor)
    preload = ','.join(cluster['spec']['postgresql']['shared_preload_libraries'])
    ext_names = [ext['name'] for ext in cluster['spec']['postgresql']['extensions']]
    lib_path = ':'.join([*(f'/extensions/{ext}/lib' for ext in ext_names), '$libdir'])
    control_path = ':'.join([*(f'/extensions/{ext}/share' for ext in ext_names), '$system'])
    options = shlex.quote(
        f'-c shared_preload_libraries={preload}'
        f" -c dynamic_library_path='{lib_path}'"
        f" -c extension_control_path='{control_path}'"
        ' -c unix_socket_directories=/tmp -c listen_addresses=127.0.0.1'
    )
    psql = 'psql -v ON_ERROR_STOP=1 -q'
    superuser = f'{psql} -h /tmp -U postgres'
    as_owner = f'PGPASSWORD={PASSWORD} {psql} -h 127.0.0.1 -U {owner} -d {name}'
    reconcile = [_extension_sql(ext) for ext in database_crd['spec']['extensions']]
    return '\n'.join([
        'set -e',
        'export PATH="$(echo /usr/lib/postgresql/*/bin):$PATH"',
        'initdb -D /tmp/data -U postgres --auth=trust >/dev/null',
        f'printf %s {shlex.quote(CNPG_PG_HBA)} > /tmp/data/pg_hba.conf',
        f'pg_ctl -D /tmp/data -w -o {options} start >/dev/null',
        f'{superuser} -c {shlex.quote(f"CREATE ROLE {owner} LOGIN PASSWORD {PASSWORD!r}")}',
        f'{superuser} -c {shlex.quote(f"CREATE DATABASE {name} OWNER {owner}")}',
        *(f'{superuser} -d {name} -c {shlex.quote(statement)}' for statement in reconcile),
        *(f'{as_owner} -c {shlex.quote(statement)}' for statement in BOOT_EXTENSIONS),
        'echo booted',
    ])  # fmt: skip


def run_on_the_operand(script: str) -> tuple[int, str]:
    """`script` under `bash` in a container of the pinned operand with the pinned `vchord` `ImageVolume` mounted."""
    require_podman(WHY)
    image = pulled(pinned('immich-database'))
    vchord = pulled(pinned('immich-vchord'))
    container = f'kluster-test-immich-database-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(container, timeout=COMMAND_TIMEOUT):
        done = process_sessions.run(
            [
                'podman', 'run', '--rm', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}', process_sessions.LOG_TO_FILE,
                f'--name={container}',
                f'--mount=type=image,source={vchord},destination=/extensions/vchord,rw=false',
                image, 'bash', '-c', script,
            ],
            timeout=2 * COMMAND_TIMEOUT,
        )  # fmt: skip
    return done.returncode, (done.stdout + done.stderr).decode(errors='replace')


@pytest.mark.asyncio
@pytest.mark.timeout(OPERAND_CASE_TIMEOUT)
async def test_an_empty_database_with_the_declared_extensions_lets_the_server_create_its_extensions() -> None:
    require_podman(WHY)
    monitor = await run_with(Autonaming(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        _ = Immich(
            'immich',
            **arguments(database_image=pinned('immich-database'), vchord_image=pinned('immich-vchord')),
        )
    status, output = run_on_the_operand(boot_on_an_empty_database(monitor))

    assert status == 0, output
    assert 'booted' in output.splitlines(), output


# -- refusals ----------------------------------------------------------------------


def refuse(**changed: Any) -> None:
    """Declare immich with `changed` in place of the test's arguments, which it refuses."""
    with pytest.raises(ValueError):
        _ = Immich('immich', **arguments(**changed))


def test_a_client_that_does_not_register_where_the_mobile_app_comes_back_is_refused() -> None:
    """The portal refuses a redirect it does not register, so every phone's sign-in would fail."""
    refuse(client=dataclasses.replace(CLIENT, native=()))


@pytest.mark.parametrize(
    'changed',
    [
        pytest.param({'vchord_image': VCHORD_IMAGE._replace(tag='1.9.9-18')}, id='vchord-major-mismatch'),
        pytest.param(
            {'database_image': DATABASE_IMAGE._replace(tag='18.5-standard-bookworm')},
            id='database-major-mismatch',
        ),
        pytest.param({'vchord_image': VCHORD_IMAGE._replace(tag='1.9.9')}, id='vchord-missing-pg-major'),
        pytest.param({'vchord_image': VCHORD_IMAGE._replace(tag='v1.9.9-19')}, id='vchord-leading-v'),
        pytest.param({'vchord_image': VCHORD_IMAGE._replace(tag='1.9.9-pg19')}, id='vchord-non-numeric-major'),
        pytest.param(
            {'database_image': DATABASE_IMAGE._replace(tag='19-standard-bookworm')},
            id='database-missing-minor',
        ),
    ],
)
def test_a_mismatched_or_malformed_vchord_and_database_tag_pair_is_refused(changed: dict[str, Any]) -> None:
    """A `vchord` extension image built for another PostgreSQL major cannot load on the operand."""
    refuse(**changed)
