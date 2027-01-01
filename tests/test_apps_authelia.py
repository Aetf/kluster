"""The portal, declared against mocks, its configuration read and served by the pinned Authelia, and the canary's run by the pinned curl.

The portal is declared with a route row, image pins and ciphertexts of the
test's own, so what is held is how the component composes what it is handed;
its clients and connectors are the census's, since the configuration is
rendered from it.
The configuration is the one the declared ConfigMap carries. Read here, it is
YAML once each `secret` expression of Authelia's template filter stands as
the file it names. The cases that need Authelia to read it run the image
`versions/apps.yaml` pins, with podman, with the filter on and a test value in every
file a `secret` and an `AUTHELIA_*_FILE` variable name: Authelia's own
validation, its own evaluation of the access-control rules, and its answers to
requests composed as Envoy's ext_authz composes them, beside the pinned Redis,
are what say the configuration holds, not a reading of the file. The
canary's run is run the same way, in the pinned curl image, against a
stand-in for `curl` that answers as the gate would. What Authelia is asked at
its command line runs one command after another in one container (`asked`),
and so do the canary's runs (`canary_runs`): each case reads its own.

Those cases run as `pinned_image` has them: skipped where podman is not on
`PATH`, failed on CI's runner, the image pulled by its digest, and every
container carrying `--rm`, a `--timeout` and the module's label
(framework/testing.md §1).

Literals written here are the upstream projects' contracts: Authelia's
configuration keys, template functions, CLI, endpoints, users file and
messages, and its database's tables; the headers Envoy's ext_authz sends; curl's options and `--write-out` variables; the Kubernetes, Gateway API and
Cilium fields, the kubelet's layout of a Secret's files and its expansion of
`$(NAME)` in a container's command and args, the sealed-secrets controller's
scope annotations, and the label Pod Security Admission reads.
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import re
import shlex
import sqlite3
import subprocess
import tarfile
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import process_sessions
import pytest
import pytest_asyncio
import yaml
from apps_authelia import (
    CANARY_IMAGE,
    CONFIG_DATA,
    CONNECTOR_DATA,
    EXPOSURE,
    GATED,
    IMAGE,
    REDIS_IMAGE,
    SECRETS_DATA,
    STORAGE_KEY_DATA,
    TARGET_IMAGE,
    WRITER_KEY_DATA,
    declare,
)
from committed_stack_files import StackFiles
from exposure_fronts import FRONTS
from k8s_base_installation import VERSIONS_CONFIG
from k8s_quantity import quantity
from mock_monitor import AUTONAME_SUFFIX, Autonaming, Recorder, declaring, run_with
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman
from pod_containers import ALONE, attached, joining
from pulumi import runtime
from shared_container import cleared

from kluster import conventions
from kluster.components.apps import Backend, storage
from kluster.components.apps.authelia import (
    AUTH_CANARY,
    CANARY_NAMESPACE,
    CANARY_PATH,
    CONFIG_SECRETS,
    CONFIGURATION,
    CONNECTOR_ACCESS_TOKEN,
    CONNECTOR_REFRESH_TOKEN,
    GATE_RULES,
    NAMESPACE,
    SECRETS,
    AccessRule,
    Admission,
    Group,
    User,
    access_rules,
    gate_endpoints,
)
from kluster.components.apps.exim import HOST as SMTP_HOST
from kluster.components.apps.exim import PORT as SMTP_PORT
from kluster.components.apps.exposure import PORTAL, Portal, route
from kluster.components.apps.memhub import server
from kluster.components.monitoring.operator_objects import type_token
from kluster.conventions.routes import PROXIED, REWRITE, Direct, Exposure, Gate, Proxied, Route
from kluster.conventions.sso import Factor
from kluster.lib.k8s import REMOTE_NODE_ENTITY, Memory, sealed_ciphertext
from kluster.lib.monitoring.jobs import CILIUM_ENVOY_JOB
from kluster.lib.versions import set_pins
from kluster.scripts.dispatch.paths import sections

pytestmark = pytest.mark.images(pinned('authelia'), pinned('authelia-redis'), pinned('auth-canary'))

ROOT = Path(__file__).resolve().parents[1]

NAMESPACE_TYPE = 'kubernetes:core/v1:Namespace'
DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
SERVICE = 'kubernetes:core/v1:Service'
CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'
CRONJOB = 'kubernetes:batch/v1:CronJob'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
SECRET_TYPE = 'kubernetes:core/v1:Secret'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
GRANT = 'crds:gateway.networking.k8s.io/v1:ReferenceGrant'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
VMRULE = type_token('VMRule')
PASSWORD = 'random:index/randomPassword:RandomPassword'

PORTAL_HOST = f'auth.{conventions.ZONE_PRIMARY}'


#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_authelia`.
LABEL = f'kluster-test={Path(__file__).stem}'


class Generating(Autonaming):
    """A monitor that answers a password's `result` and `bcryptHash` as the random provider would, each naming the password, and names an object given none as the provider does."""

    def computed(self, args: runtime.MockResourceArgs) -> dict[str, Any]:
        outputs = super().computed(args)
        if args.typ != PASSWORD:
            return outputs
        return {**outputs, 'result': f'drawn-{args.name}', 'bcryptHash': f'digest-of-drawn-{args.name}'}


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def portal() -> Recorder:
    """The portal, declared with the test's route, pins and ciphertexts, and beside it a gated row's routes in `GATED`."""
    monitor = await run_with(Generating(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = declare()
        for gate in Gate:
            _ = route(
                f'gated-{gate.value}',
                Route(f'gated-{gate.value}', internet=PROXIED, gate=gate),
                namespace=GATED,
                backend=Backend(service='application', port=80),
            )
    return monitor


def deployment(monitor: Recorder, name: str) -> dict[str, Any]:
    (found,) = [it.inputs for it in monitor.of_type(DEPLOYMENT) if it.inputs['metadata']['name'] == name]
    return found


def service(monitor: Recorder, name: str) -> dict[str, Any]:
    (found,) = [it.inputs for it in monitor.of_type(SERVICE) if it.inputs['metadata']['name'] == name]
    return found


def pod_of(monitor: Recorder, name: str = 'authelia') -> dict[str, Any]:
    return deployment(monitor, name)['spec']['template']


def container_of(monitor: Recorder, name: str = 'authelia') -> dict[str, Any]:
    (container,) = pod_of(monitor, name)['spec']['containers']
    return container


def canary(monitor: Recorder) -> dict[str, Any]:
    (cronjob,) = [it.inputs for it in monitor.of_type(CRONJOB)]
    return cronjob


def canary_pod(monitor: Recorder) -> dict[str, Any]:
    return canary(monitor)['spec']['jobTemplate']['spec']['template']


def every_pod(monitor: Recorder) -> list[dict[str, Any]]:
    """Every pod template the component declares: the server's, Redis's, the target's and the canary's."""
    return [*(it.inputs['spec']['template'] for it in monitor.of_type(DEPLOYMENT)), canary_pod(monitor)]


def volume_at(pod: Mapping[str, Any], container: Mapping[str, Any], path: str) -> dict[str, Any]:
    """The pod's volume the container mounts at `path`, or whose mount holds `path`."""
    (mount,) = [
        it for it in container['volumeMounts'] if path == it['mountPath'] or path.startswith(f'{it["mountPath"]}/')
    ]
    (volume,) = [it for it in pod['spec']['volumes'] if it['name'] == mount['name']]
    return volume


def env(container: Mapping[str, Any]) -> dict[str, Any]:
    return {it['name']: it for it in container.get('env', [])}


def config_map(monitor: Recorder, name: str) -> dict[str, Any]:
    """The ConfigMap a pod names `name`: the name the provider generates for one the program states none for."""
    (found,) = [
        it.inputs
        for it in monitor.of_type(CONFIG_MAP)
        if 'name' not in it.inputs['metadata'] and f'{it.name}-{AUTONAME_SUFFIX}' == name
    ]
    return found


def raw_configuration(monitor: Recorder) -> str:
    """The configuration the ConfigMap carries, which the pod mounts at the path the server is started with."""
    container = container_of(monitor)
    assert container['args'] == ['--config', CONFIGURATION]
    (mount,) = [it for it in container['volumeMounts'] if it['mountPath'] == CONFIGURATION]
    volume = volume_at(pod_of(monitor), container, CONFIGURATION)
    return config_map(monitor, volume['configMap']['name'])['data'][mount['subPath']]


#: A `secret` expression of Authelia's template filter, as the configuration
#: writes every one: the file it reads, then `mindent` and `msquote`.
SECRET = re.compile(r'\{\{ secret "([^"]+)" \| mindent \d+ "\|" \| msquote \}\}')

#: The read of the users file, which writes nothing into the configuration.
USERS_READ = re.compile(r'\{\{ \$users := fileContent "[^"]+" \}\}')


def configuration(monitor: Recorder) -> dict[str, Any]:
    """The configuration as YAML, each `secret` expression standing as `secret:<the file it reads>`."""
    text = USERS_READ.sub('', raw_configuration(monitor))
    assert '{{' not in SECRET.sub('', text), 'an expression of the template filter this reading does not model'
    return yaml.safe_load(SECRET.sub(lambda found: f'"secret:{found.group(1)}"', text))


def sealed_secret(monitor: Recorder, name: str) -> dict[str, Any]:
    (found,) = [it.inputs for it in monitor.of_type(SEALED_SECRET) if it.inputs['metadata']['name'] == name]
    return found


# -- what the gate names ---------------------------------------------------------


def gated_routes(monitor: Recorder) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Every route that carries the gate, with the ExternalAuth filter it carries."""
    return [
        (it.inputs, flt['externalAuth'])
        for it in monitor.of_type(HTTP_ROUTE)
        for rule in it.inputs['spec']['rules']
        for flt in rule.get('filters', [])
        if flt['type'] == 'ExternalAuth'
    ]


def test_every_gate_names_the_service_the_component_declares(portal: Recorder) -> None:
    """The filter on a gated row and on the canary's route asks a Service this component declares, at its namespace, name and port."""
    declared = service(portal, PORTAL.service)
    routes = gated_routes(portal)

    assert {found['metadata']['namespace'] for found, _ in routes} == {GATED, CANARY_NAMESPACE}
    for _, ext in routes:
        ref = ext['backendRef']
        assert (ref['namespace'], ref['name']) == (declared['metadata']['namespace'], declared['metadata']['name'])
        assert ref['port'] in {port['port'] for port in declared['spec']['ports']}


def test_the_grant_lets_every_gated_routes_namespace_name_the_service_the_component_declares(
    portal: Recorder,
) -> None:
    """A route in another namespace names the Service only where a grant in the Service's namespace allows it, the canary's among them."""
    declared = service(portal, PORTAL.service)
    (grant,) = [it.inputs for it in portal.of_type(GRANT)]

    for found, ext in gated_routes(portal):
        assert found['metadata']['namespace'] != ext['backendRef']['namespace']
        assert grant['metadata']['namespace'] == ext['backendRef']['namespace']
        assert {
            'group': 'gateway.networking.k8s.io',
            'kind': 'HTTPRoute',
            'namespace': found['metadata']['namespace'],
        } in grant['spec']['from']
    assert {'group': '', 'kind': 'Service', 'name': declared['metadata']['name']} in grant['spec']['to']


def test_the_gates_checks_from_another_node_reach_the_port_the_gate_asks(portal: Recorder) -> None:
    """Envoy asks the portal as its node, which another node's default-deny refuses, so one rule admits that node to the port alone.

    The port is the one the server listens on behind the Service port every
    gate names, and the pods are the ones that Service sends the check to.
    """
    declared = service(portal, PORTAL.service)
    (port,) = declared['spec']['ports']
    named = {it['name']: it['containerPort'] for it in container_of(portal)['ports']}
    asked = {ext['backendRef']['port'] for _, ext in gated_routes(portal)}
    rules = [
        (policy, rule)
        for policy in portal.of_type(POLICY)
        if policy.inputs['metadata']['namespace'] == NAMESPACE
        for spec in (policy.inputs.get('spec', {}), *policy.inputs.get('specs', []))
        for rule in spec.get('ingress', [])
    ]
    (checks,) = [(policy, rule) for policy, rule in rules if REMOTE_NODE_ENTITY in rule.get('fromEntities', [])]
    policy, rule = checks

    assert asked == {port['port']}
    assert policy.inputs['spec']['endpointSelector'] == {'matchLabels': declared['spec']['selector']}
    assert rule == {
        'fromEntities': [REMOTE_NODE_ENTITY],
        'toPorts': [{'ports': [{'port': str(int(named[port['targetPort']])), 'protocol': port['protocol']}]}],
    }


def test_the_server_listens_on_the_portals_port_which_its_service_and_probes_reach(portal: Recorder) -> None:
    declared = service(portal, PORTAL.service)
    container = container_of(portal)
    (port,) = declared['spec']['ports']
    named = {it['name']: it['containerPort'] for it in container['ports']}

    assert declared['spec']['selector'].items() <= pod_of(portal)['metadata']['labels'].items()
    assert named[port['targetPort']] == port['port'] == PORTAL.port
    assert configuration(portal)['server']['address'] == f'tcp://:{PORTAL.port}/'
    for probe in ('startupProbe', 'readinessProbe', 'livenessProbe'):
        assert container[probe]['httpGet'] == {'path': '/api/health', 'port': port['targetPort']}


@pytest.mark.parametrize(
    'paths',
    [
        {Gate.SESSION: '/api/verify/', Gate.BASIC: '/api/authz/ext-authz-basic/'},
        {Gate.SESSION: '/api/authz/ext-authz', Gate.BASIC: '/api/authz/ext-authz-basic/'},
    ],
    ids=['outside-the-prefix', 'no-trailing-slash'],
)
def test_a_portal_path_the_server_serves_no_gate_endpoint_at_is_refused(paths: Mapping[Gate, str]) -> None:
    foreign = Portal(namespace=NAMESPACE, service='authelia', port=9091, paths=paths, identity_headers=('remote-user',))

    with pytest.raises(ValueError, match='serves no authorization endpoint'):
        _ = gate_endpoints(foreign)


def test_every_basic_strategy_caches_for_the_basic_forms_lifespan(portal: Recorder) -> None:
    """The Basic form's cache rides each endpoint that checks Basic credentials."""
    (basic,) = [it for endpoint in gate_endpoints(PORTAL) for it in endpoint.strategies if 'Basic' in it.schemes]
    held = [
        strategy
        for endpoint in configuration(portal)['server']['endpoints']['authz'].values()
        for strategy in endpoint['authn_strategies']
        if 'Basic' in strategy.get('schemes', [])
    ]

    assert held
    for strategy in held:
        assert strategy['scheme_basic_cache_lifespan'] == basic.basic_cache_lifespan


# -- the pods --------------------------------------------------------------------


def test_the_namespaces_enforce_restricted_and_the_portals_is_the_one_the_ported_values_open_in(
    portal: Recorder,
) -> None:
    namespaces = {it.inputs['metadata']['name']: it.inputs for it in portal.of_type(NAMESPACE_TYPE)}

    assert set(namespaces) == {NAMESPACE, CANARY_NAMESPACE}
    for found in namespaces.values():
        assert found['metadata']['labels']['pod-security.kubernetes.io/enforce'] == 'restricted'
    assert PORTAL.namespace == NAMESPACE
    for value in (
        SECRETS,
        CONFIG_SECRETS,
        conventions.sealed.CONNECTOR_SECRETS,
        conventions.sealed.AUTHELIA_STORAGE_KEY,
    ):
        assert sealed_secret(portal, value.name)['metadata']['namespace'] == NAMESPACE == value.namespace


def test_every_pod_runs_as_a_user_that_is_not_root_on_a_read_only_root(portal: Recorder) -> None:
    """`restricted` refuses a pod that does not say it runs as a user that is not root."""
    for pod in every_pod(portal):
        context = pod['spec']['securityContext']
        assert context['runAsNonRoot'] is True
        assert context['seccompProfile'] == {'type': 'RuntimeDefault'}
        (container,) = pod['spec']['containers']
        assert container['securityContext']['allowPrivilegeEscalation'] is False
        assert container['securityContext']['capabilities'] == {'drop': ['ALL']}
        assert container['securityContext']['readOnlyRootFilesystem'] is True


def test_a_pod_whose_image_names_no_numeric_user_states_one(portal: Recorder) -> None:
    """The server's image runs as root, Redis's and curl's as a name: each pod states a number (rfc-008 §10.2)."""
    for pod in (pod_of(portal), pod_of(portal, 'authelia-redis'), canary_pod(portal)):
        context = pod['spec']['securityContext']
        # The mock hands numbers back as floats, so the user is held to a whole one.
        assert context['runAsUser'] == int(context['runAsUser']) > 0


def test_every_pod_stays_through_an_outage_of_the_uplink_with_cpu_and_memory_limits(portal: Recorder) -> None:
    """The portal declares that it keeps working then: every pod tolerates its node's unreachability.

    Every pod carries both limits, since a pod may be placed on a cloud node,
    where etcd shares the cores (declarative/workloads.md §1).
    """
    for pod in every_pod(portal):
        assert {it['key'] for it in pod['spec'].get('tolerations', [])} == {'node.kubernetes.io/unreachable'}
        (container,) = pod['spec']['containers']
        assert {'cpu', 'memory'} <= container['resources']['limits'].keys()
        assert {'cpu', 'memory'} <= container['resources']['requests'].keys()


def test_a_verification_past_the_go_runtimes_limit_fits_under_the_servers_memory_threshold(portal: Recorder) -> None:
    """`GOMEMLIMIT` is where the runtime collects the freed hash buffers, and it can overshoot it by a live one.

    At the threshold under the container's limit the kernel all but stops the
    server (declarative/physical.md §2), so both fit under it. The buffer is
    the larger of the two argon2id parameters the stored hashes carry,
    `m=131072`, in KiB.

    Go writes the limit with a `B` after the binary suffix (`640MiB`), the
    Kubernetes quantity without it (`640Mi`).
    """
    (container,) = pod_of(portal)['spec']['containers']
    (go_limit,) = (it['value'] for it in container['env'] if it['name'] == 'GOMEMLIMIT')
    request, limit = (int(quantity(container['resources'][it]['memory'])) // 2**20 for it in ('requests', 'limits'))
    memory = Memory(request, limit)
    assert memory.threshold is not None
    assert quantity(go_limit.removesuffix('B')) + 131072 * 2**10 <= memory.threshold * 2**20


def test_no_pod_carries_a_service_account_token(portal: Recorder) -> None:
    for pod in every_pod(portal):
        assert pod['spec']['automountServiceAccountToken'] is False


def test_the_server_is_handed_no_service_link_variables(portal: Recorder) -> None:
    """The kubelet names a Service's link variables after it, `AUTHELIA_…` here, and Authelia reads every such variable as configuration."""
    assert pod_of(portal)['spec']['enableServiceLinks'] is False


def test_one_server_holds_the_database_at_a_time(portal: Recorder) -> None:
    spec = deployment(portal, 'authelia')['spec']

    assert spec['replicas'] == 1
    assert spec['strategy'] == {'type': 'Recreate'}


# -- the claim -------------------------------------------------------------------


def test_the_users_and_the_database_are_on_the_claim_backed_up_as_precious_and_protected(portal: Recorder) -> None:
    name = storage.claim_name('storage', 1)
    (logical,) = [it.name for it in portal.of_type(CLAIM) if it.inputs['metadata']['name'] == name]
    config = configuration(portal)
    pod, container = pod_of(portal), container_of(portal)
    (source,) = [it.inputs for it in portal.of_type(SOURCE)]

    for path in (config['authentication_backend']['file']['path'], config['storage']['local']['path']):
        assert volume_at(pod, container, path)['persistentVolumeClaim']['claimName'] == name
    assert source['spec']['sourcePVC'] == name
    assert source['metadata']['labels'][conventions.RETENTION_LABEL] == conventions.PRECIOUS.name
    assert portal.options_of(logical, CLAIM).protect is True


def test_the_claims_movers_run_as_the_server_so_they_read_and_write_its_files(portal: Recorder) -> None:
    (source,) = [it.inputs for it in portal.of_type(SOURCE)]
    user = pod_of(portal)['spec']['securityContext']['runAsUser']

    assert source['spec']['restic']['moverSecurityContext']['runAsUser'] == user


def test_the_namespace_is_one_whose_backups_the_bucket_holds_and_its_writer_key_backs_the_claim(
    portal: Recorder,
) -> None:
    (repository,) = [it.inputs for it in portal.of_type(SEALED_SECRET) if it.inputs['metadata']['name'] == 'storage']

    assert conventions.BackupFamily.VOLSYNC in conventions.BACKED_NAMESPACES[NAMESPACE]
    assert repository['spec']['encryptedData'] == WRITER_KEY_DATA


def test_the_sessions_redis_holds_no_claim(portal: Recorder) -> None:
    """Losing the sessions costs a sign-in, so they are kept in memory alone (rfc-008 §4.2)."""
    pod = pod_of(portal, 'authelia-redis')

    assert all('persistentVolumeClaim' not in volume for volume in pod['spec']['volumes'])
    assert {'--save', '', '--appendonly', 'no'} <= set(container_of(portal, 'authelia-redis')['args'])


# -- the secrets -----------------------------------------------------------------


def secret_file(monitor: Recorder, path: str) -> tuple[str, str]:
    """The Secret and its data key a file the server's container reads is, by the kubelet's layout: one file per key."""
    pod, container = pod_of(monitor), container_of(monitor)
    (mount,) = [it for it in container['volumeMounts'] if path.startswith(f'{it["mountPath"]}/')]
    volume = volume_at(pod, container, path)
    return volume['secret']['secretName'], path.removeprefix(f'{mount["mountPath"]}/')


def test_every_secret_the_server_reads_from_a_variable_is_a_key_of_a_secret_it_mounts(portal: Recorder) -> None:
    """`AUTHELIA_<key>_FILE` names the file the server reads `<key>` of its configuration from."""
    variables = {name: it['value'] for name, it in env(container_of(portal)).items() if name.endswith('_FILE')}
    read = {secret_file(portal, path) for path in variables.values()}

    assert read == {(SECRETS.name, key) for key in SECRETS.keys} | {
        (conventions.sealed.AUTHELIA_STORAGE_KEY.name, key) for key in conventions.sealed.AUTHELIA_STORAGE_KEY.keys
    }
    for name, path in variables.items():
        assert name == f'AUTHELIA_{path.rsplit("/", 1)[1]}_FILE'


def digests(monitor: Recorder) -> tuple[str, dict[str, str]]:
    """The name of the Secret of the drawn clients' digests, and what it holds."""
    (found,) = monitor.of_type(SECRET_TYPE)
    # The SDK marks a Secret's `stringData` secret whatever it is given.
    return f'{found.name}-{AUTONAME_SUFFIX}', found.inputs['stringData']['value']


def test_the_configuration_reads_every_key_of_the_ported_configuration_secret_of_the_connectors_and_of_the_digests(
    portal: Recorder,
) -> None:
    """A file it names that no Secret holds stops the server at its start, and a key it does not read is a client it does not register."""
    read = {secret_file(portal, path) for path in SECRET.findall(raw_configuration(portal))}
    drawn, held = digests(portal)

    assert read == {
        (value.name, key) for value in (CONFIG_SECRETS, conventions.sealed.CONNECTOR_SECRETS) for key in value.keys
    } | {(drawn, key) for key in held}


def test_the_ported_secrets_are_declared_namespace_wide_and_the_ones_sealed_here_strict(portal: Recorder) -> None:
    for value, data in ((SECRETS, SECRETS_DATA), (CONFIG_SECRETS, CONFIG_DATA)):
        declared = sealed_secret(portal, value.name)
        assert declared['metadata']['annotations'] == {'sealedsecrets.bitnami.com/namespace-wide': 'true'}
        assert declared['spec']['encryptedData'] == data
    for value, data in (
        (conventions.sealed.AUTHELIA_STORAGE_KEY, STORAGE_KEY_DATA),
        (conventions.sealed.CONNECTOR_SECRETS, CONNECTOR_DATA),
    ):
        declared = sealed_secret(portal, value.name)
        assert declared['metadata']['annotations'] == {'sealedsecrets.bitnami.com/strict': 'true'}
        assert declared['spec']['encryptedData'] == data


def test_the_stacks_configuration_holds_every_key_the_ported_secrets_are_read_with(
    committed_stack_files: StackFiles,
) -> None:
    """The `apps` stack's file carries the ported ciphertexts, which the program reads by these keys."""
    configured = cast(
        'dict[str, dict[str, str]]',
        committed_stack_files.config(conventions.STACK_NAMES.apps)[
            f'{committed_stack_files.project}:{conventions.sealed.CONFIG_KEY}'
        ],
    )

    for value in (SECRETS, CONFIG_SECRETS):
        assert set(sealed_ciphertext(value, configured).of(value)) == set(value.keys)
        assert set(configured[value.name]) == set(value.keys)


def test_redis_takes_the_password_the_server_reads_for_it(portal: Recorder) -> None:
    redis = container_of(portal, 'authelia-redis')
    password = env(redis)['REDIS_PASSWORD']['valueFrom']['secretKeyRef']
    server_reads = secret_file(portal, env(container_of(portal))['AUTHELIA_SESSION_REDIS_PASSWORD_FILE']['value'])
    session = configuration(portal)['session']['redis']
    redis_service = service(portal, 'authelia-redis')

    assert (password['name'], password['key']) == server_reads
    assert session['host'] == redis_service['metadata']['name']
    assert session['port'] == redis_service['spec']['ports'][0]['port']
    assert redis_service['spec']['selector'].items() <= pod_of(portal, 'authelia-redis')['metadata']['labels'].items()


def test_the_server_starts_after_the_redis_its_configuration_names(portal: Recorder) -> None:
    """It exits at its start where a ping of Redis fails."""
    session = configuration(portal)['session']['redis']
    (wait,) = pod_of(portal)['spec']['initContainers']

    assert wait['command'][-2:] == [session['host'], str(session['port'])]


def test_the_server_is_declared_behind_the_deployment_its_redis_service_selects(portal: Recorder) -> None:
    """So an apply that rolls both rolls Redis first."""
    session = configuration(portal)['session']['redis']
    selector = service(portal, session['host'])['spec']['selector']
    (redis,) = [
        it.name
        for it in portal.of_type(DEPLOYMENT)
        if selector.items() <= it.inputs['spec']['template']['metadata']['labels'].items()
    ]

    behind = portal.depends_on('authelia', DEPLOYMENT)
    assert [urn for urn in behind if urn.endswith(f'{DEPLOYMENT}::{redis}')], behind


# -- the clients -----------------------------------------------------------------


@pytest.mark.parametrize('client', conventions.sso.CLIENTS, ids=lambda client: client.name)
def test_every_client_is_rendered_from_its_census_row(portal: Recorder, client: conventions.sso.Client) -> None:
    oidc = configuration(portal)['identity_providers']['oidc']
    (rendered,) = [it for it in oidc['clients'] if it['client_name'] == client.name]

    if not client.drawn:
        for field, part in (('client_id', 'ID'), ('client_secret', 'SECRET')):
            assert secret_file(portal, rendered[field].removeprefix('secret:')) == (
                CONFIG_SECRETS.name,
                f'OIDC_CLIENTS_{client.name.upper()}_{part}',
            )
    assert rendered['redirect_uris'] == list(conventions.sso.redirect_uris(client))
    assert rendered['token_endpoint_auth_method'] == client.token_endpoint_auth.value
    assert rendered['scopes'] == [scope.value for scope in client.scopes]
    assert rendered.get('require_pkce', False) is client.pkce
    if client.pkce:
        assert rendered['pkce_challenge_method'] == 'S256'
    assert ('refresh_token' in rendered['grant_types']) is (conventions.sso.Scope.OFFLINE_ACCESS in client.scopes)
    if client.id_token:
        assert oidc['claims_policies'][rendered['claims_policy']] == {
            'id_token': [claim.value for claim in client.id_token]
        }
    else:
        assert 'claims_policy' not in rendered


@pytest.mark.asyncio(loop_scope='module')
async def test_a_drawn_clients_application_is_handed_the_secret_the_portal_holds_the_digest_of() -> None:
    """Each of the two reads one draw: the application the secret itself, and the portal its digest alone."""
    monitor = await run_with(Generating(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        component = declare()
    drawn = [client.name for client in conventions.sso.CLIENTS if client.drawn]
    handed = {client: await secret.future() for client, secret in component.client_secrets.items()}
    name, held = digests(monitor)
    oidc = configuration(monitor)['identity_providers']['oidc']

    assert drawn
    assert sorted(handed) == sorted(drawn)
    for client in drawn:
        (rendered,) = [it for it in oidc['clients'] if it['client_name'] == client]
        assert rendered['client_id'] == client
        assert secret_file(monitor, rendered['client_secret'].removeprefix('secret:')) == (name, client)
        assert held[client] == f'digest-of-{handed[client]}'


@pytest.mark.parametrize('connector', conventions.sso.CONNECTORS, ids=lambda connector: connector.name)
def test_every_connector_is_rendered_from_its_census_row(
    portal: Recorder, connector: conventions.sso.Connector
) -> None:
    """Its identifier is its name in the clear, and what is sealed of it is read from its own keys of the connectors' Secret."""
    oidc = configuration(portal)['identity_providers']['oidc']
    (rendered,) = [it for it in oidc['clients'] if it['client_id'] == connector.name]

    def sealed(key: str) -> str:
        (path,) = [
            path
            for path in SECRET.findall(raw_configuration(portal))
            if secret_file(portal, path) == (conventions.sealed.CONNECTOR_SECRETS.name, key)
        ]
        return f'secret:{path}'

    assert rendered['client_secret'] == sealed(conventions.sealed.connector_digest_key(connector))
    if connector.redirects is conventions.sso.Redirects.SEALED:
        assert rendered['redirect_uris'] == [sealed(conventions.sealed.connector_redirect_key(connector))]
    else:
        assert rendered['redirect_uris'] == list(connector.redirects)
    assert rendered['token_endpoint_auth_method'] == connector.token_endpoint_auth.value
    assert (rendered['public'], rendered['require_pkce'], rendered['pkce_challenge_method']) == (False, True, 'S256')


@pytest.mark.parametrize('connector', conventions.sso.CONNECTORS, ids=lambda connector: connector.name)
def test_every_connectors_tokens_are_ones_its_resource_server_takes(
    portal: Recorder, connector: conventions.sso.Connector
) -> None:
    """The memory service's own check and challenge are the other side: the algorithm it verifies, the audience it is handed, the scopes it has a caller ask for.

    The portal grants an audience the request does not name only in the
    implicit mode, and issues a refresh token only to a client with its grant.
    A scope beyond the ones the service asks for is one nothing here needs.
    """
    oidc = configuration(portal)['identity_providers']['oidc']
    (rendered,) = [it for it in oidc['clients'] if it['client_id'] == connector.name]
    assert connector.resource == conventions.sso.MEMORY_APPLICATION, 'a resource server this case does not know'
    audience = conventions.sso.audience(conventions.routes.EXPOSURES[connector.resource])
    taking = server.Tokens(issuer=conventions.sso.issuer(EXPOSURE).url, audience=audience)

    assert rendered['access_token_signed_response_alg'] == taking.algorithm
    assert rendered['audience'] == [taking.audience]
    assert rendered['requested_audience_mode'] == 'implicit'
    assert sorted(rendered['scopes']) == sorted(server.SCOPES)
    assert {'authorization_code', 'refresh_token'} <= set(rendered['grant_types'])


@pytest.mark.parametrize('connector', conventions.sso.CONNECTORS, ids=lambda connector: connector.name)
def test_every_connector_is_under_a_lifespan_the_configuration_defines(
    portal: Recorder, connector: conventions.sso.Connector
) -> None:
    """One it names and does not find stops the server at its start, and one it does not name leaves it the default, whose refresh token is gone between two conversations."""
    oidc = configuration(portal)['identity_providers']['oidc']
    (rendered,) = [it for it in oidc['clients'] if it['client_id'] == connector.name]
    lifespan = oidc['lifespans']['custom'][rendered['lifespan']]

    assert lifespan == {
        'access_token': conventions.duration(CONNECTOR_ACCESS_TOKEN),
        'refresh_token': conventions.duration(CONNECTOR_REFRESH_TOKEN),
    }


@pytest.mark.parametrize(
    'client', (*conventions.sso.CLIENTS, *conventions.sso.CONNECTORS), ids=lambda client: client.name
)
def test_every_clients_policy_admits_its_grants_in_order_and_denies_everyone_else(
    portal: Recorder, client: conventions.sso.Client | conventions.sso.Connector
) -> None:
    """Authelia's own default is `two_factor`, which would admit any subject the portal knows."""
    oidc = configuration(portal)['identity_providers']['oidc']
    (rendered,) = [it for it in oidc['clients'] if it['client_name'] == client.name]
    policy = oidc['authorization_policies'][rendered['authorization_policy']]

    assert policy['default_policy'] == 'deny'
    assert policy['rules'] == [
        {'policy': grant.factor.value, 'subject': f'group:{grant.group}'} for grant in client.policy
    ]


# -- the notifier ----------------------------------------------------------------


def test_the_notifier_speaks_plain_smtp_to_the_relay(portal: Recorder) -> None:
    """The relay offers no STARTTLS, so Authelia is told not to require it."""
    smtp = configuration(portal)['notifier']['smtp']

    assert smtp['address'] == f'smtp://{SMTP_HOST}:{SMTP_PORT}'
    assert smtp['disable_require_tls'] is True


def test_the_servers_pods_carry_the_label_the_relay_admits_senders_by(portal: Recorder) -> None:
    assert conventions.MAIL_SENDER_LABEL.items() <= pod_of(portal)['metadata']['labels'].items()


# -- the access control ----------------------------------------------------------


def test_the_access_control_denies_by_default_names_no_network_and_regulates_by_user(portal: Recorder) -> None:
    """The first element of `X-Forwarded-For` is the client's own word, so neither a rule nor regulation may key on it."""
    config = configuration(portal)
    access = config['access_control']

    assert access['default_policy'] == 'deny'
    assert 'networks' not in access
    assert all('networks' not in rule for rule in access['rules'])
    assert config['regulation']['modes'] == ['user']


@pytest.mark.parametrize('build', [lambda: Group(''), lambda: User('')], ids=['nameless-group', 'nameless-user'])
def test_a_subject_that_names_nobody_is_refused(build: Any) -> None:
    with pytest.raises(ValueError, match='names no'):
        _ = build()


#: A census of one gated row and one ungated, and an admission for each name.
_CENSUS = (Exposure(routes=(Route('gated', internet=PROXIED, gate=Gate.SESSION), Route('open', internet=PROXIED))),)
_ADMIT = Admission(Group('users'), Factor.ONE)


@pytest.mark.parametrize(
    ('admissions', 'named'),
    [({'gated': _ADMIT, 'open': _ADMIT}, 'open'), ({}, 'gated')],
    ids=['ungated-row', 'unadmitted-row'],
)
def test_an_admission_on_no_gated_row_or_a_gated_row_with_none_is_refused(
    admissions: Mapping[str, Admission], named: str
) -> None:
    """A rule exists for each gated row and no other name: one on a name the gate does not guard is refused, and so is a gated row that would deny everyone."""
    with pytest.raises(ValueError, match=rf"\['{named}'\]"):
        _ = access_rules(_CENSUS, admissions)


@pytest.mark.parametrize(
    'internet', [pytest.param(PROXIED, id='proxied'), pytest.param(Direct('the case'), id='direct')]
)
@pytest.mark.asyncio
async def test_a_gated_row_gets_the_filter_and_its_access_rule_whichever_way_its_name_is_published(
    internet: Proxied | Direct,
) -> None:
    """The gate asks the portal, and the portal denies what no rule admits, so a gated row with one of the two is open or denies everyone."""
    row = Route('gated', internet=internet, gate=Gate.SESSION)
    monitor = await run_with(Recorder(), stack='apps')
    async with declaring():
        route('gated', row, namespace=GATED, backend=Backend(service='application', port=80))

    assert [ext['http']['path'] for _, ext in gated_routes(monitor)] == [PORTAL.paths[Gate.SESSION]]
    assert access_rules((Exposure(routes=(row,)),), {'gated': _ADMIT}) == (
        AccessRule((f'gated.{conventions.ZONE_PRIMARY}',), _ADMIT),
    )


# -- the canary ------------------------------------------------------------------


def canary_route(monitor: Recorder) -> dict[str, Any]:
    (found,) = [it.inputs for it in monitor.of_type(HTTP_ROUTE) if it.inputs['metadata']['name'] == 'auth-canary']
    return found


def canary_gateways(monitor: Recorder) -> set[str]:
    return {parent['name'] for parent in canary_route(monitor)['spec']['parentRefs']}


def test_the_canarys_path_is_guarded_by_the_gate_every_session_gated_row_carries(portal: Recorder) -> None:
    """The canary watches the mechanism the gated rows ride: its filter is the one `route` emits for the session form."""
    (rule,) = canary_route(portal)['spec']['rules']
    (session,) = [
        ext
        for found, ext in gated_routes(portal)
        if found['metadata']['namespace'] == GATED and ext['http']['path'] == PORTAL.paths[Gate.SESSION]
    ]

    assert [it['externalAuth'] for it in rule['filters']] == [session]


def test_the_canarys_route_serves_its_path_on_the_portals_name_from_the_target(portal: Recorder) -> None:
    found = canary_route(portal)
    (rule,) = found['spec']['rules']
    (backend,) = rule['backendRefs']
    target = service(portal, backend['name'])

    assert found['spec']['hostnames'] == [PORTAL_HOST]
    assert {parent['namespace'] for parent in found['spec']['parentRefs']} == {conventions.GATEWAY_NAMESPACE}
    # The Gateways the portal's name answers at.
    assert canary_gateways(portal) == {conventions.GATEWAY_INTERNET, conventions.GATEWAY_LAN}
    assert rule['matches'] == [{'path': {'type': 'PathPrefix', 'value': CANARY_PATH}}]
    assert found['metadata']['namespace'] == target['metadata']['namespace'] == CANARY_NAMESPACE
    assert backend['port'] in {port['port'] for port in target['spec']['ports']}
    target_pod = pod_of(portal, target['metadata']['name'])
    assert target['spec']['selector'].items() <= target_pod['metadata']['labels'].items()


def test_the_canary_requests_its_route_and_is_held_to_the_portal_it_is_sent_to(portal: Recorder) -> None:
    """A refusal redirects to the portal the configuration names, so that is the one the canary accepts."""
    (container,) = canary_pod(portal)['spec']['containers']
    variables = {name: it['value'] for name, it in env(container).items()}
    (cookie,) = configuration(portal)['session']['cookies']

    assert [variables['CANARY_HOST']] == canary_route(portal)['spec']['hostnames']
    assert variables['CANARY_PATH'] == CANARY_PATH
    assert variables['CANARY_PORTAL'] == cookie['authelia_url']


def test_the_canary_is_handed_the_home_gateways_address_and_none_of_the_clusters_front(portal: Recorder) -> None:
    """A request at the front's address is answered on the canary's own node, by an Envoy no visitor to the front reaches; at home that Envoy is the visitors' own."""
    internet = FRONTS
    front = {
        *cast('Mapping[str, str]', internet.node_private_ips).values(),
        *cast('Mapping[str, str]', internet.node_guas).values(),
        internet.balancer_v4,
        internet.balancer_v6,
    }
    pod = canary_pod(portal)
    (container,) = pod['spec']['containers']

    assert [address for address in front if str(address) in json.dumps(pod)] == []
    assert env(container)['CANARY_HOME']['value'] in {
        str(address) for address in conventions.sso.issuer(EXPOSURE).addresses
    }


def test_a_portal_published_past_the_proxy_is_refused() -> None:
    """Its name is the balancer's address, which the canary's own node answers, so the canary would pass while the visitors' Envoys do not."""
    direct = Exposure(routes=(Route('auth', internet=Direct('the case'), lan=REWRITE),))

    with pytest.raises(ValueError, match='published past the proxy'):
        _ = declare(exposure=direct)


def test_the_canarys_schedule_and_deadlines_are_its_jobs(portal: Recorder) -> None:
    """The cron line, the run's deadline and its starting deadline are the ones the family's rules are derived from."""
    cronjob = canary(portal)
    minute, *rest = cronjob['spec']['schedule'].split()

    assert cronjob['metadata'] == {'name': AUTH_CANARY.cronjob, 'namespace': AUTH_CANARY.namespace}
    assert rest == ['*', '*', '*', '*']
    assert minute == f'*/{int(AUTH_CANARY.period.total_seconds() // 60)}'
    assert cronjob['spec']['jobTemplate']['spec']['activeDeadlineSeconds'] == AUTH_CANARY.deadline.total_seconds()
    assert AUTH_CANARY.starting_deadline is not None
    assert cronjob['spec']['startingDeadlineSeconds'] == AUTH_CANARY.starting_deadline.total_seconds()


def _threshold(expr: str) -> dt.timedelta:
    """The age a stale alert fires past, in the duration syntax its expression ends in."""
    found = re.search(r'> (\d+)([wdhms])$', expr)
    assert found is not None, expr
    unit = {'w': 'weeks', 'd': 'days', 'h': 'hours', 'm': 'minutes', 's': 'seconds'}[found[2]]
    return dt.timedelta(**{unit: int(found[1])})


def test_the_canarys_rules_watch_the_cronjob_declared_beside_them_and_their_playbook_exists(portal: Recorder) -> None:
    """A canary that is not refused or stops running raises an alert, held to the CronJob declared beside it."""
    cronjob = canary(portal)
    spec = cronjob['spec']['jobTemplate']['spec']
    (rules_object,) = [
        it.inputs for it in portal.of_type(VMRULE) if it.inputs['metadata']['name'] == AUTH_CANARY.cronjob
    ]
    (group,) = [it for it in rules_object['spec']['groups'] if it['name'] == AUTH_CANARY.cronjob]
    selector = f'{{namespace="{cronjob["metadata"]["namespace"]}", cronjob="{cronjob["metadata"]["name"]}"}}'
    rules = {rule['alert']: rule for rule in group['rules']}
    (stale,) = (rule for name, rule in rules.items() if name.endswith('Stale'))
    (failed,) = (rule for name, rule in rules.items() if name.endswith('Failed'))
    period = dt.timedelta(minutes=int(cronjob['spec']['schedule'].split()[0].removeprefix('*/')))

    assert rules_object['metadata']['namespace'] == cronjob['metadata']['namespace']
    assert failed['for'] == conventions.duration(dt.timedelta(seconds=spec['activeDeadlineSeconds']))
    assert _threshold(stale['expr']) == conventions.max_age(period)
    for rule in group['rules']:
        assert selector in rule['expr'], rule['expr']
        document, section = rule['annotations']['playbook'].split(' §')
        assert section in sections((ROOT / document).read_text())


def test_an_open_gate_is_an_alert_of_its_own_for_each_cluster_the_canarys_route_forwards_to(portal: Recorder) -> None:
    """Every series a rule selects is of the one cluster the declared route forwards to at a Gateway, by the name Cilium gives a backend.

    A name that is off by a word selects no series, and the alert is silent
    for good. The cluster is the backend's namespace, Service and port, under
    the Gateway's own configuration object. The alerts differ in name, since
    two of one name reach the phone as one push under one title.
    """
    found = canary_route(portal)
    (backend,) = found['spec']['rules'][0]['backendRefs']
    rules = [
        rule
        for it in portal.of_type(VMRULE)
        for group in it.inputs['spec']['groups']
        if group['name'] == GATE_RULES.name
        for rule in group['rules']
    ]
    read: list[str] = []
    for rule in rules:
        selected = [
            (metric, dict(it.split('=', 1) for it in matchers.split(', ')))
            for metric, matchers in re.findall(r'(\w+)\{([^}]*)\}', rule['expr'])
        ]
        assert {metric for metric, _ in selected} == {
            'envoy_cluster_upstream_rq_total',
            'envoy_cluster_upstream_rq_pending_total',
            'envoy_cluster_upstream_cx_none_healthy',
        }
        assert {matchers['job'] for _, matchers in selected} == {f'"{CILIUM_ENVOY_JOB}"'}
        (cluster,) = {matchers['envoy_cluster_name'] for _, matchers in selected}
        read.append(cluster.strip('"'))

    assert sorted(read) == sorted(
        f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-{gateway}/'
        f'{found["metadata"]["namespace"]}_{backend["name"]}_{int(backend["port"])}'
        for gateway in canary_gateways(portal)
    )
    assert len({rule['alert'] for rule in rules}) == len(rules)


def test_the_canarys_run_is_the_script_the_cronjob_mounts(portal: Recorder) -> None:
    pod = canary_pod(portal)
    (container,) = pod['spec']['containers']
    script = container['command'][-1]
    volume = volume_at(pod, container, script)

    assert container['command'][0] == 'sh'
    assert config_map(portal, volume['configMap']['name'])['data'][script.rsplit('/', 1)[1]].startswith('#!/bin/sh')


# -- the exposure ----------------------------------------------------------------


def test_the_portals_routes_forward_to_its_service_ungated_on_internet_and_at_home(portal: Recorder) -> None:
    found = [it.inputs for it in portal.of_type(HTTP_ROUTE) if it.inputs['metadata']['namespace'] == NAMESPACE]

    assert {parent['name'] for it in found for parent in it['spec']['parentRefs']} == {
        conventions.GATEWAY_INTERNET,
        conventions.GATEWAY_LAN,
    }
    for each in found:
        (rule,) = each['spec']['rules']
        assert each['spec']['hostnames'] == [PORTAL_HOST]
        assert [it['type'] for it in rule['filters']] == ['RequestHeaderModifier']
        assert rule['backendRefs'] == [{'name': PORTAL.service, 'port': PORTAL.port}]


def test_a_gated_portal_is_refused() -> None:
    with pytest.raises(ValueError, match='gated by itself'):
        _ = declare(exposure=Exposure(routes=(Route('auth', internet=PROXIED, lan=REWRITE, gate=Gate.SESSION),)))


@pytest.mark.parametrize(
    'row', [Route('auth', internet=PROXIED), Route('auth', internet=PROXIED, media=REWRITE)], ids=['internet', 'media']
)
def test_a_portal_with_no_home_side_on_lan_is_refused(row: Route) -> None:
    """It declares that it keeps working while the uplink is down, which a portal reached through the uplink alone does not."""
    with pytest.raises(ValueError, match='no home side on `lan`'):
        _ = declare(exposure=Exposure(routes=(row,)))


def test_an_exposure_with_no_route_on_internet_is_refused() -> None:
    with pytest.raises(ValueError, match='one route on `internet`'):
        _ = declare(exposure=Exposure(routes=(Route('auth', lan=REWRITE),)))


# -- the pinned images -----------------------------------------------------------


@dataclass(frozen=True)
class Placed:
    """A file laid into the container before it starts: its bytes and mode, owned by root."""

    content: bytes
    mode: int = 0o644


#: The pin each image the portal is declared with stands for.
PINS = {
    str(IMAGE): 'authelia',
    str(REDIS_IMAGE): 'authelia-redis',
    str(CANARY_IMAGE): 'auth-canary',
    str(TARGET_IMAGE): 'auth-canary-target',
}


@dataclass(frozen=True)
class AsPod:
    """What a container here takes from a pod's one container: the pin its `image` stands for, and the user and group the pod's `securityContext` states."""

    pin: str
    user: int
    group: int

    @classmethod
    def of(cls, pod: Mapping[str, Any]) -> AsPod:
        (container,) = pod['spec']['containers']
        context = pod['spec']['securityContext']
        return cls(PINS[container['image']], int(context['runAsUser']), int(context['runAsGroup']))


def _create(
    name: str,
    who: AsPod,
    argv: Sequence[str],
    files: Mapping[str, Placed],
    *,
    env: Mapping[str, str] | None = None,
    tmpfs: tuple[str, ...] = ('/tmp',),
    scratch: bool = True,
    network: Sequence[str] = ALONE,
) -> None:
    """A container running `argv`, created as `who`, from its pinned image, with every capability dropped on a read-only root, its files laid in.

    `argv` takes the place of the image's entrypoint and command, as a pod's
    container's command and args do. The files are laid in before the start,
    owned by root, through a stream `podman cp` reads, because the podman a
    case reaches may run where the case's files are not. `network` is the
    options of its network. Without `scratch`, podman mounts none of its own
    scratch filesystems on the root, and the container can write in `tmpfs`
    alone.
    """
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode='w') as tar:
        for path, placed in files.items():
            member = tarfile.TarInfo(path.lstrip('/'))
            member.size, member.mode, member.uid, member.gid = len(placed.content), placed.mode, 0, 0
            tar.addfile(member, io.BytesIO(placed.content))
    _ = process_sessions.run(
        [
            'podman',
            'create',
            '--rm',
            f'--timeout={CONTAINER_TIMEOUT}',
            f'--label={LABEL}',
            process_sessions.LOG_TO_FILE,
            f'--name={name}',
            *network,
            '--read-only',
            f'--read-only-tmpfs={"true" if scratch else "false"}',
            '--cap-drop=all',
            '--security-opt=no-new-privileges',
            f'--user={who.user}:{who.group}',
            *(f'--tmpfs={path}:mode=1777' for path in tmpfs),
            *(f'--env={key}={value}' for key, value in (env or {}).items()),
            f'--entrypoint={json.dumps(argv[:1])}',
            pulled(pinned(who.pin)),
            *argv[1:],
        ],
        timeout=COMMAND_TIMEOUT,
        check=True,
    )
    if files:
        _ = process_sessions.run(
            ['podman', 'cp', '--archive=false', '-', f'{name}:/'],
            input=archive.getvalue(),
            timeout=COMMAND_TIMEOUT,
            check=True,
        )


def _name(role: str) -> str:
    return f'kluster-test-authelia-{role}-{uuid.uuid4().hex[:12]}'


def run_pinned(
    who: AsPod,
    script: str,
    files: Mapping[str, Placed],
    env: Mapping[str, str] | None = None,
    tmpfs: tuple[str, ...] = ('/tmp',),
    timeout: float = COMMAND_TIMEOUT,
    scratch: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """`script` in a container run as `who`, from its pinned image, on a read-only root and ended by `timeout`; `scratch` is `_create`'s."""
    require_podman('the configuration and the canary are run by the pinned images')
    name = _name(who.pin)
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        _create(name, who, ('sh', '-c', script), files, env=env, tmpfs=tmpfs, scratch=scratch)
        return process_sessions.run(['podman', 'start', '--attach', name], timeout=timeout)


@dataclass(frozen=True)
class Scenario:
    """One command of a container that runs several in turn: its words, the variables set for it alone, and the shell line run ahead of it."""

    argv: Sequence[str]
    env: Mapping[str, str] | None = None
    ahead: str = ':'


@dataclass(frozen=True)
class Runs:
    """What one container's scenarios left: the status and the output of each that ended, by name, and the container's own status and stderr."""

    ended: Mapping[str, tuple[int, str]]
    status: int
    said: str

    def of(self, scenario: str) -> tuple[int, str]:
        """The scenario's status and output, which fails the case where the container ended before the scenario did."""
        assert scenario in self.ended, (
            f'the container ended with status {self.status} before {scenario!r} did: {self.said}'
        )
        return self.ended[scenario]


#: The bound on one scenario of a container that runs several, a stop-loss: a
#: scenario that ran into it is killed, and the ones after it run.
SCENARIO_TIMEOUT = COMMAND_TIMEOUT

#: What a container's user can write in on a read-only root: `/tmp` and the
#: scratch filesystems podman mounts.
SCRATCH = ('/tmp', '/var/tmp', '/dev/shm', '/dev/mqueue')

#: The scratch filesystem that holds a scenario's output until it is printed,
#: apart from every directory a pod has.
SAID = '/said'


def case_timeout(scenarios: int) -> int:
    """The bound on a case that reads one of a container's `scenarios`, any of which can be the one that runs them all.

    The image's pull, the check before it, the container's creation, the copy
    into it, its removal, and its run. A stop-loss, which nothing asserts on.
    """
    return PULL_TIMEOUT + 5 * COMMAND_TIMEOUT + scenarios * SCENARIO_TIMEOUT


def in_turn(
    who: AsPod,
    scenarios: Mapping[str, Scenario],
    files: Mapping[str, Placed],
    *,
    env: Mapping[str, str],
    setup: str,
    layout: str = ':',
    directories: tuple[str, ...] = (),
) -> Runs:
    """Each of `scenarios` run in turn in one container run as `who`, each finding what it would find in a container to itself.

    `setup` runs once. Ahead of each scenario every process an earlier one
    left is killed, the scratch filesystems and `directories`, all the
    container's user can write in but `SAID`, are emptied, and `layout` writes
    into them again; a line that fails there ends the container. `timeout`
    executes the scenario's command, as the pod's runtime does, whatever a
    shell makes of its first word. A scenario that ended is one line of the
    output: its status, what it wrote to either stream, and its name.
    """
    said = f'{SAID}/output'
    steps = ['set -eu', setup]
    for name, scenario in scenarios.items():
        variables = ''.join(f'{key}={shlex.quote(value)} ' for key, value in (scenario.env or {}).items())
        steps += [
            cleared(*SCRATCH, *directories),
            layout,
            scenario.ahead,
            'status=0',
            f'{variables}timeout -s KILL {SCENARIO_TIMEOUT} {shlex.join(scenario.argv)} > {said} 2>&1 || status=$?',
            f'echo "$status" "$(base64 -w 0 {said})" {shlex.quote(name)}',
        ]
    ran = run_pinned(
        who,
        '\n'.join(steps),
        files,
        env=env,
        tmpfs=('/tmp', SAID, *directories),
        timeout=COMMAND_TIMEOUT + len(scenarios) * SCENARIO_TIMEOUT,
    )
    # A line cut short has no newline, and is the split's last.
    lines = [line.split(' ', 2) for line in ran.stdout.decode().split('\n')[:-1]]
    ended = {name: (int(status), base64.b64decode(output).decode(errors='replace')) for status, output, name in lines}
    return Runs(ended, ran.returncode, ran.stderr.decode())


#: The one value every key of the server's Secrets holds here: long enough for
#: every key Authelia holds to a length, and ending in a newline, as the sealed
#: session password does, which Authelia trims from the file it reads it from
#: and Redis's variable carries as the Secret holds it.
TEST_SECRET = 'a-test-value-long-enough-for-every-key-0123456789abcdef\n'

#: The password of every user of the server's users file.
USER_PASSWORD = 'the-password-of-every-test-user'

#: Writes the users file where the configuration reads it: `admin` in
#: `admins`, and `nobody` in no group.
USERS = """hash=$(authelia crypto hash generate argon2 --password "$USER_PASSWORD" --no-confirm | sed 's/^Digest: //')
cat > {users} <<EOF
users:
  admin: {{displayname: Admin, email: admin@example.com, password: '$hash', groups: [admins]}}
  nobody: {{displayname: Nobody, email: nobody@example.com, password: '$hash', groups: []}}
EOF
"""

#: Writes a test value into every file the configuration and the server's
#: variables read, as the pod's Secrets would: a key pair for the provider, a
#: client identifier and a hashed secret for each client whose values are
#: sealed, a hashed secret for each connector, one hash for them all, which
#: costs the most of what is written here, a `bcrypt` one for each client whose
#: secret is drawn, and an address for each connector whose own is sealed, and
#: `TEST_SECRET` for each of the server's own secrets. The configuration's `secret` paths are
#: rewritten to where the values are written, since the root is read-only, and
#: so is the Redis it dials, to `REDIS_AT`.
FILL = """set -eu
mkdir -p /tmp/config-secrets /tmp/connector-secrets /tmp/client-digests /tmp/secrets
cd /tmp/config-secrets
authelia crypto pair rsa generate --directory . >/dev/null
mv private.pem {jwks}
for key in {ids}; do printf %s "client-$key" > "$key"; done
digest=$(authelia crypto hash generate pbkdf2 --variant sha512 --password a-secret --no-confirm | sed 's/^Digest: //')
for key in {secrets}; do printf %s "$digest" > "$key"; done
cd /tmp/connector-secrets
for key in {digests}; do printf %s "$digest" > "$key"; done
for key in {redirects}; do printf %s "https://vendor.example/$key" > "$key"; done
cd /tmp/client-digests
digest=$(authelia crypto hash generate bcrypt --cost 10 --password a-secret --no-confirm | sed 's/^Digest: //')
for client in {drawn}; do printf %s "$digest" > "$client"; done
for variable in {variables}; do
  file=/tmp/secrets/$variable
  printf %s "$TEST_SECRET" > "$file"
  export "$variable=$file"
done
sed -e 's#{config}/#/tmp/config-secrets/#g' -e 's#{connectors}/#/tmp/connector-secrets/#g' -e 's#{clients}/#/tmp/client-digests/#g' -e "s#{redis}#$REDIS_AT#" {configuration} > /tmp/configuration.yml
"""


def users_file(monitor: Recorder) -> str:
    return configuration(monitor)['authentication_backend']['file']['path']


def _server_script(monitor: Recorder, then: str) -> str:
    variables = env(container_of(monitor))
    keys = CONFIG_SECRETS.keys
    # Where the configuration reads each Secret's files.
    directories = {
        secret_file(monitor, path)[0]: path.rsplit('/', 1)[0] for path in SECRET.findall(raw_configuration(monitor))
    }
    return (
        FILL.format(
            jwks='OIDC_JWKS_ISSUER_PRIVATE_KEY',
            ids=' '.join(key for key in keys if key.endswith('_ID')),
            secrets=' '.join(key for key in keys if key.endswith('_SECRET')),
            variables=' '.join(name for name in variables if name.endswith('_FILE')),
            digests=' '.join(conventions.sealed.connector_digest_key(it) for it in conventions.sso.CONNECTORS),
            redirects=' '.join(
                conventions.sealed.connector_redirect_key(it)
                for it in conventions.sso.CONNECTORS
                if it.redirects is conventions.sso.Redirects.SEALED
            ),
            drawn=' '.join(client.name for client in conventions.sso.CLIENTS if client.drawn),
            clients=directories[digests(monitor)[0]],
            config=directories[CONFIG_SECRETS.name],
            connectors=directories[conventions.sealed.CONNECTOR_SECRETS.name],
            redis=configuration(monitor)['session']['redis']['host'],
            configuration=CONFIGURATION,
        )
        + USERS.format(users=users_file(monitor))
        + then
    )


def _server_env(monitor: Recorder) -> dict[str, str]:
    variables = env(container_of(monitor))
    return {
        'X_AUTHELIA_CONFIG_FILTERS': variables['X_AUTHELIA_CONFIG_FILTERS']['value'],
        'TEST_SECRET': TEST_SECRET,
        'REDIS_AT': '127.0.0.1',
        'USER_PASSWORD': USER_PASSWORD,
    }


type Check = tuple[str, ...]


def rule_urls() -> list[str]:
    """A URL every access rule matches: each of its names, and the canary's path on the portal's name."""
    urls = [f'https://{domain}/' for rule in access_rules() for domain in rule.domains]
    return [*urls, f'https://{PORTAL_HOST}{CANARY_PATH}']


#: The checks the cases below ask Authelia for, each a URL and the flags that
#: say who asks: a subject in no group and nobody at all, for every rule; and
#: an administrator on the portal's name, on the canary's path and beside it.
UNGROUPED: list[Check] = [(url, '--username', 'nobody-in-any-group') for url in rule_urls()]
UNSIGNED: list[Check] = [(url,) for url in rule_urls()]
ADMINISTRATOR: list[Check] = [
    (f'https://{PORTAL_HOST}{path}', '--username', 'someone', '--groups', 'admins')
    for path in (CANARY_PATH, '/settings')
]
#: `dav`, asked for by the user its rule names, and by another user, in a group of that name.
WEBDAV: list[Check] = [
    (f'https://dav.{conventions.ZONE_PRIMARY}/', *flags)
    for flags in (('--username', 'webdav'), ('--username', 'someone', '--groups', 'webdav,users'))
]

#: The two runs of Authelia's own validation, by name.
VALIDATION = 'the validation'
WITHOUT_USERS = 'the validation without the users file'


def questions(users: str) -> dict[str, Scenario]:
    """Everything asked of Authelia at its command line, by name: a check's is its words. `users` is the users file's path."""
    validation = ('authelia', 'validate-config', '--config', '/tmp/configuration.yml')
    evaluation = ('authelia', 'access-control', 'check-policy', '--config', '/tmp/configuration.yml', '--url')
    return {
        VALIDATION: Scenario(validation),
        WITHOUT_USERS: Scenario(validation, ahead=f'rm {users}'),
        **{
            shlex.join(check): Scenario((*evaluation, *check))
            for check in (*UNGROUPED, *UNSIGNED, *ADMINISTRATOR, *WEBDAV)
        },
    }


#: The bound on a case that reads an answer of Authelia's.
ASKED_CASE_TIMEOUT = case_timeout(len(questions('')))


@pytest.fixture(scope='module')
def asked(portal: Recorder) -> Runs:
    """The pinned Authelia's answers to `questions`, run as the server's pod runs, with the declared configuration and every secret it reads filled.

    The secrets are filled once, since making them is most of what a run
    costs, and each question finds the files as they were filled: the shell
    keeps an archive of them, where no command it runs can write.
    """
    users = users_file(portal)
    directory = users.rsplit('/', 1)[0]
    return in_turn(
        AsPod.of(pod_of(portal)),
        questions(users),
        {CONFIGURATION: Placed(raw_configuration(portal).encode())},
        env=_server_env(portal),
        setup=_server_script(portal, f'cd / && filled=$(tar -c tmp/* {directory.lstrip("/")}/* | base64 -w 0)'),
        layout='printf %s "$filled" | base64 -d | tar -x',
        directories=(directory,),
    )


@pytest.mark.timeout(ASKED_CASE_TIMEOUT)
def test_the_pinned_authelia_loads_the_declared_configuration_without_an_error_or_a_warning(asked: Runs) -> None:
    status, out = asked.of(VALIDATION)

    assert status == 0, out
    assert 'Configuration parsed and loaded successfully without errors.' in out, out


@pytest.mark.timeout(ASKED_CASE_TIMEOUT)
def test_the_pinned_authelia_refuses_the_configuration_where_the_users_file_is_absent(
    portal: Recorder, asked: Runs
) -> None:
    """Past the configuration, it would write an example file, whose administrator's password is published, and serve it from its next start."""
    status, out = asked.of(WITHOUT_USERS)

    assert status != 0, out
    assert f'open {users_file(portal)}: no such file or directory' in out, out


#: A schema below the migrations that change every token's row twice in one
#: transaction, and as many tokens as take the second change's journal out of
#: SQLite's memory. It is the newest one that v4.39.4 knows, so a pin put back
#: to that release passes as well, with nothing to migrate.
SCHEMA = 22
TOKENS = 1000


def _with_tokens(schema: bytes, path: Path) -> bytes:
    """The database `schema`, written at `path`, with `TOKENS` refresh tokens and the access token of each.

    What a token's row holds encrypted is the value the schema keeps to tell
    its key by, since up to `SCHEMA` a ciphertext opens in any column.
    """
    _ = path.write_bytes(schema)
    held = sqlite3.connect(path)
    ((sealed,),) = held.execute("SELECT value FROM encryption WHERE name = 'check'")
    for table in ('oauth2_access_token_session', 'oauth2_refresh_token_session'):
        columns = [str(row[1]) for row in held.execute(f'PRAGMA table_info({table})') if row[1] != 'id']
        row = dict.fromkeys(columns, 'x' * 40) | {'active': 1, 'revoked': 0, 'session_data': sealed}
        _ = held.executemany(
            f'INSERT INTO {table} ({", ".join(columns)}) VALUES ({", ".join("?" * len(columns))})',
            [[*(row | {'request_id': str(it), 'signature': str(it)}).values()] for it in range(TOKENS)],
        )
    held.commit()
    held.close()
    return path.read_bytes()


def test_the_pinned_authelia_migrates_a_grown_database_with_what_the_servers_pod_can_write(
    portal: Recorder, tmp_path: Path
) -> None:
    """The server migrates its database as it starts, and exits at each start where that fails.

    A pin that knows no schema above `SCHEMA` says that there is nothing to
    migrate, which its command counts as an error and the server does not.
    """
    pod = pod_of(portal)
    who, (container,) = AsPod.of(pod), pod['spec']['containers']
    path = configuration(portal)['storage']['local']['path']
    claim = path.rsplit('/', 1)[0]
    writable = [
        mount['mountPath']
        for mount in container['volumeMounts']
        if 'emptyDir' in volume_at(pod, container, mount['mountPath'])
    ]
    migrate = shlex.join(
        ('authelia', 'storage', 'migrate', 'up', '--sqlite.path', path, '--encryption-key', TEST_SECRET.strip())
    )

    # The image names a configuration file, which the command does without.
    env = {'X_AUTHELIA_CONFIG': ''}

    made = run_pinned(who, f'{migrate} --target {SCHEMA} >&2 && base64 {path}', {}, env, tmpfs=(claim, '/tmp'))
    assert made.returncode == 0, made.stderr.decode()
    grown = _with_tokens(base64.b64decode(made.stdout), tmp_path / 'db.sqlite3')
    done = run_pinned(
        who,
        f'cp /grown {path} && {migrate}',
        {'/grown': Placed(grown)},
        env,
        tmpfs=(claim, *writable),
        scratch=False,
    )

    out = (done.stdout + done.stderr).decode()
    assert done.returncode == 0 or 'schema already up to date' in out, out


def policies(asked: Runs, checks: Sequence[Check]) -> list[str]:
    """The policy the pinned Authelia applies to each of `checks`, by its own evaluation of the rules."""
    found: list[str] = []
    for check in checks:
        status, out = asked.of(shlex.join(check))
        assert status == 0, out
        applied = re.findall(r"^The policy '(\w+)'", out, re.MULTILINE)
        assert len(applied) == 1, out
        found += applied
    return found


@pytest.mark.timeout(ASKED_CASE_TIMEOUT)
def test_a_signed_in_subject_with_no_groups_is_refused_wherever_a_rule_applies(asked: Runs) -> None:
    """Groups are the portal's own record of a subject, so a subject in none is denied wherever a rule names a group."""
    assert policies(asked, UNGROUPED) == ['deny'] * len(UNGROUPED)


@pytest.mark.timeout(ASKED_CASE_TIMEOUT)
def test_no_rule_lets_a_request_through_without_a_sign_in(asked: Runs) -> None:
    """A `bypass` would answer for no subject, and a client's own identity headers would then pass to the application."""
    assert 'bypass' not in policies(asked, UNSIGNED)


@pytest.mark.timeout(ASKED_CASE_TIMEOUT)
def test_the_administrators_sign_in_to_the_canarys_path_and_to_nothing_on_the_portal_beside_it(asked: Runs) -> None:
    assert policies(asked, ADMINISTRATOR) == ['one_factor', 'deny']


@pytest.mark.timeout(ASKED_CASE_TIMEOUT)
def test_a_rule_on_a_user_admits_that_user_in_no_group_and_no_one_else(asked: Runs) -> None:
    """`dav`'s rule names the user `webdav`, so a group of that name would not be what it admits."""
    assert policies(asked, WEBDAV) == ['one_factor', 'deny']


# -- the served portal -----------------------------------------------------------
#
# The pinned server serves the declared configuration beside the pinned
# Redis, in one network namespace with nothing but its loopback, and a client
# of the pinned curl image asks it every request below in one run, each as the
# gateway composes it.

#: The headers Envoy's ext_authz sends the portal beside the request's own
#: `Host` and path: the scheme and the client's address the filter forwards.
ENVOY_HEADERS = ('X-Forwarded-Proto: https', 'X-Forwarded-For: 192.0.2.1')


@dataclass(frozen=True)
class Ask:
    """One request of the client's run: its path, its headers, and the user whose session cookie it carries, if any."""

    path: str
    headers: tuple[str, ...]
    session: str | None = None


def _asks() -> dict[str, Ask]:
    session, basic = PORTAL.paths[Gate.SESSION], PORTAL.paths[Gate.BASIC]
    return {
        # Envoy asks at the form's path with the request's own path after it.
        'session-none': Ask(session + CANARY_PATH, ENVOY_HEADERS),
        'basic-none': Ask(basic + CANARY_PATH, ENVOY_HEADERS),
        'session-admin': Ask(session + CANARY_PATH, ENVOY_HEADERS, session='admin'),
        'session-forged-groups': Ask(session + CANARY_PATH, (*ENVOY_HEADERS, 'Remote-Groups: admins'), 'nobody'),
        'session-no-slash': Ask(session.rstrip('/') + CANARY_PATH, ENVOY_HEADERS),
    }


#: The users the client signs in.
SIGNED_IN = ('admin', 'nobody')


def _client_script() -> str:
    """The client's run: wait for the server, sign each user in, then ask each request and print its answer's head.

    The users sign in at once, because the portal holds back its answer to
    each sign-in for a second, so that the time it took tells nothing.
    """
    lines = [
        'set -u',
        'A=http://127.0.0.1:9091',
        'for i in $(seq 60); do curl -fsS -o /dev/null "$A/api/health" && break; sleep 0.1; done',
        'signin() {',
        f'  curl -sS -D - -o /dev/null -H "Host: {PORTAL_HOST}" -H "X-Forwarded-Proto: https" \\',
        '    -H "Content-Type: application/json" \\',
        '    --data "{\\"username\\":\\"$1\\",\\"password\\":\\"$USER_PASSWORD\\",\\"keepMeLoggedIn\\":false}" \\',
        '    "$A/api/firstfactor" | sed -n "s/^[Ss]et-[Cc]ookie: \\(authelia_session=[^;]*\\).*/$1 \\1/p"',
        '}',
        f'COOKIES=$({" & ".join(f"signin {user}" for user in SIGNED_IN)} & wait)',
        *(f'COOKIE_{user}=$(echo "$COOKIES" | sed -n "s/^{user} //p")' for user in SIGNED_IN),
    ]
    for case, ask in _asks().items():
        flags = [f'-H "Host: {PORTAL_HOST}"', *(f'-H "{header}"' for header in ask.headers)]
        if ask.session:
            flags.append(f'-H "Cookie: $COOKIE_{ask.session}"')
        lines += [f'echo "== {case}"', f'curl -sS -o /dev/null -D - {" ".join(flags)} "$A{ask.path}"']
    return '\n'.join(lines) + '\n'


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str]


def _answers(out: str) -> dict[str, Answer]:
    found: dict[str, Answer] = {}
    for block in out.split('== ')[1:]:
        case, *lines = block.strip().splitlines()
        (status,) = [int(line.split()[1]) for line in lines if line.startswith('HTTP/')]
        headers = {
            key.strip().lower(): value.strip() for key, _, value in (line.partition(':') for line in lines[1:]) if value
        }
        found[case] = Answer(status, headers)
    return found


#: Holds the server's start until its Redis answers on its port, which
#: Authelia dials once as it starts, exiting where nothing answers. Any
#: reply to a `PING` is an answer, the `NOAUTH` refusal among them. The wait,
#: and the client's for the server's health, are stop-losses inside the case's
#: bound, so a Redis that does not answer ends the server's run with the line
#: below and fails the case naming it.
REDIS_WAIT = """timeout 15 sh -c 'until printf "PING\\r\\n" | nc -w 1 127.0.0.1 6379 | grep -q .; do sleep 0.2; done' \\
  || {{ echo "Redis did not answer on 127.0.0.1:6379"; exit 1; }}
"""


def _kubelet_expanded(text: str, variables: Mapping[str, str]) -> str:
    """A container's command or args element as the kubelet runs it: `$(NAME)` of a defined variable is its value, `$$` is `$`, the rest stands."""
    return re.sub(
        r'\$(\$|\(([^)]*)\))', lambda found: '$' if found[1] == '$' else variables.get(found[2], found[0]), text
    )


@pytest.fixture(scope='module')
def served(portal: Recorder, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Answer]:
    """The served portal's answer to each request of `_asks`, by its case.

    Redis starts first and holds the network namespace the server and the
    client join, so the namespace stands whatever the server does. It runs its
    declared container's command and args as the kubelet hands them over, its
    password variable holding `TEST_SECRET`, which the server reads from its
    own file: a Redis that holds a password other than the one the server
    sends refuses the server's start, and every case fails. A run that
    gets no answer fails naming the state of the server and of Redis, and
    their own output.
    """
    require_podman('the configuration is served by the pinned Authelia')
    redis, server, client = _name('redis'), _name('server'), _name('client')
    users = users_file(portal)
    declared = container_of(portal, 'authelia-redis')
    # Each of Redis's variables is a key of the server's Secret, which holds the
    # test value under every key.
    variables = dict.fromkeys(env(declared), TEST_SECRET)
    scratch = tmp_path_factory.mktemp('served')
    with process_sessions.removing(client, server, redis, timeout=COMMAND_TIMEOUT):
        _create(
            redis,
            AsPod.of(pod_of(portal, 'authelia-redis')),
            [_kubelet_expanded(it, variables) for it in (*declared['command'], *declared['args'])],
            {},
            env=variables,
            tmpfs=('/data',),
        )
        with attached(redis, scratch) as store:
            # A Redis that ended has no namespace left to join.
            running = process_sessions.run(['podman', 'wait', '--condition=running', redis], timeout=COMMAND_TIMEOUT)
            assert running.returncode == 0, running.stderr.decode()
            _create(
                server,
                AsPod.of(pod_of(portal)),
                (
                    'sh',
                    '-c',
                    _server_script(
                        portal,
                        REDIS_WAIT.format() + 'exec authelia --config /tmp/configuration.yml\n',
                    ),
                ),
                {CONFIGURATION: Placed(raw_configuration(portal).encode())},
                env=_server_env(portal),
                tmpfs=('/tmp', users.rsplit('/', 1)[0]),
                network=joining(redis),
            )
            _create(
                client,
                AsPod.of(canary_pod(portal)),
                ('sh', '-c', _client_script()),
                {},
                env={'USER_PASSWORD': USER_PASSWORD},
                network=joining(redis),
            )
            with attached(server, scratch) as authelia:
                done = process_sessions.run(['podman', 'start', '--attach', client], timeout=COMMAND_TIMEOUT * 4)
                out = (done.stdout + done.stderr).decode()
                assert (authelia.ended, store.ended) == (None, None), out
                answers = _answers(out)
                assert set(answers) == set(_asks()), out
    return answers


def test_the_session_form_redirects_a_request_with_no_session_to_the_portal_naming_it(
    served: dict[str, Answer],
) -> None:
    """Envoy asks at the form's path with the request's own after it; the portal reads the request back out of it."""
    answer = served['session-none']

    assert answer.status == 302
    assert answer.headers['location'].startswith(f'https://{PORTAL_HOST}/?rd=')
    assert f'rd=https%3A%2F%2F{PORTAL_HOST}%2Fcanary' in answer.headers['location']


def test_the_basic_form_challenges_a_request_with_no_credential(served: dict[str, Answer]) -> None:
    assert served['basic-none'].status == 401


def test_the_session_form_passes_an_administrator_to_the_canarys_path_with_the_identity_headers(
    served: dict[str, Answer],
) -> None:
    answer = served['session-admin']

    assert answer.status == 200
    assert answer.headers['remote-user'] == 'admin'
    assert answer.headers['remote-groups'] == 'admins'
    assert set(PORTAL.identity_headers) <= set(answer.headers)


def test_a_subject_with_no_groups_who_sends_its_own_groups_is_refused(served: dict[str, Answer]) -> None:
    """The portal reads a subject's groups from its own record: `Remote-Groups` from the client is not read (Aetf/kluster-ops#78)."""
    answer = served['session-forged-groups']

    assert answer.status == 403
    assert 'remote-groups' not in answer.headers


def test_the_trailing_slash_of_a_form_path_is_what_keeps_the_requests_path(served: dict[str, Answer]) -> None:
    """Without it, the request's path runs into the endpoint's name and the portal authorizes no request at all."""
    assert all(path.endswith('/') for path in PORTAL.paths.values())
    assert served['session-no-slash'].status == 400


# -- the canary's run ------------------------------------------------------------


#: A stand-in for `curl` laid ahead of the image's on `PATH`: it prints the
#: arguments it was called with, then answers `--write-out` as the gate would.
#: A call that pins the name to an address is the one at home, which
#: `HOME_ANSWER` and `HOME_STATUS` answer; any other is the one from outside.
FAKE_CURL = b"""#!/bin/sh
echo "called: $*" >&2
case " $* " in
*" --resolve "*) printf %s "$HOME_ANSWER"; exit "$HOME_STATUS" ;;
esac
printf %s "$OUTSIDE_ANSWER"
exit "$OUTSIDE_STATUS"
"""

#: The two roads a run asks on, as it names them.
ROADS = ('outside', 'home')

#: What the gate answers with a refusal, by the run's name: the status and the
#: address it redirects to, if any.
REFUSALS = {
    'unauthorized': ('401', ''),
    'redirect-to-the-portal': ('302', f'https://{PORTAL_HOST}/?rd=https%3A%2F%2F{PORTAL_HOST}%2Fcanary&rm=GET'),
}
#: Its other answers, by the run's name.
OTHER_ANSWERS = {
    'served': ('200', ''),
    'not-found': ('404', ''),
    'forbidden': ('403', ''),
    'error': ('500', ''),
    'redirect-elsewhere': ('302', 'https://elsewhere.example/'),
    'redirect-to-a-lookalike': ('302', f'https://{PORTAL_HOST}.elsewhere.example/'),
}
#: The run nothing answers, and `curl`'s error for a connection refused.
UNANSWERED = 'unanswered'
CURL_ERROR = 'Failed to connect to the address after 0 ms'
#: Every answer of a gate, by name: what `curl` writes for it, an error last where there is one, and its status.
GATES = {
    **{name: (f'{code} {address} ', 0) for name, (code, address) in (REFUSALS | OTHER_ANSWERS).items()},
    UNANSWERED: (f'000  {CURL_ERROR}', 7),
}

#: The bound on a case that reads a run of the canary's.
CANARY_CASE_TIMEOUT = case_timeout(len(ROADS) * len(GATES))


def _gate_answers(road: str, gate: str) -> dict[str, str]:
    """The stand-in's variables for a run where the gate on `road` answers as `gate`, and the other road's refuses."""
    answers = {it: GATES[gate] if it == road else GATES['unauthorized'] for it in ROADS}
    return {
        f'{it.upper()}_{part}': str(value)
        for it, pair in answers.items()
        for part, value in zip(('ANSWER', 'STATUS'), pair, strict=True)
    }


@pytest.fixture(scope='module')
def canary_runs(portal: Recorder) -> Runs:
    """The canary's run, in the pinned curl image as the CronJob's pod, against a gate that answers each of `GATES` on each of `ROADS`."""
    pod = canary_pod(portal)
    (container,) = pod['spec']['containers']
    script_path = container['command'][-1]
    volume = volume_at(pod, container, script_path)
    script = config_map(portal, volume['configMap']['name'])['data'][script_path.rsplit('/', 1)[1]]
    return in_turn(
        AsPod.of(pod),
        {
            f'{road}-{gate}': Scenario(container['command'], env=_gate_answers(road, gate))
            for road in ROADS
            for gate in GATES
        },
        {script_path: Placed(script.encode()), '/fake/curl': Placed(FAKE_CURL, 0o755)},
        env={name: it['value'] for name, it in env(container).items()},
        setup='export PATH="/fake:$PATH"',
    )


def canary_run(runs: Runs, road: str, gate: str) -> tuple[int, str]:
    """The status and output of the canary's run where the gate on `road` answers as `gate`."""
    return runs.of(f'{road}-{gate}')


@pytest.mark.timeout(CANARY_CASE_TIMEOUT)
@pytest.mark.parametrize('road', ROADS)
@pytest.mark.parametrize('gate', REFUSALS)
def test_the_canary_passes_on_a_refusal_of_both_its_requests(
    portal: Recorder, canary_runs: Runs, road: str, gate: str
) -> None:
    """Both ask for the canary's path at the portal's name, which only the one at home is pinned to an address."""
    status, out = canary_run(canary_runs, road, gate)
    called = [line for line in out.splitlines() if line.startswith('called: ')]
    pinned = [found[1] for line in called if (found := re.search(r'--resolve (\S+)', line))]
    (container,) = canary_pod(portal)['spec']['containers']

    assert status == 0, out
    assert len(called) == len(ROADS), out
    assert all(line.endswith(f' https://{PORTAL_HOST}{CANARY_PATH}') for line in called)
    assert pinned == [f'{PORTAL_HOST}:443:{env(container)["CANARY_HOME"]["value"]}']


@pytest.mark.timeout(CANARY_CASE_TIMEOUT)
@pytest.mark.parametrize('road', ROADS)
@pytest.mark.parametrize('gate', OTHER_ANSWERS)
def test_the_canary_fails_on_anything_but_a_refusal_on_either_road(canary_runs: Runs, road: str, gate: str) -> None:
    """The target's own answer is the gate failing open; a 403 or a 5xx is the gateway's, without the portal's answer."""
    status, out = canary_run(canary_runs, road, gate)

    assert status == 1, out
    assert [line for line in out.splitlines() if 'FAILED' in line and f' {road}: ' in line], out


@pytest.mark.timeout(CANARY_CASE_TIMEOUT)
@pytest.mark.parametrize('road', ROADS)
def test_the_canary_fails_when_nothing_answers_on_either_road(canary_runs: Runs, road: str) -> None:
    status, out = canary_run(canary_runs, road, UNANSWERED)

    assert status == 1, out
    assert [
        line for line in out.splitlines() if f' {road}: FAILED — no answer' in line and line.endswith(CURL_ERROR)
    ], out


@pytest.mark.parametrize('pod, user', [('authelia-redis', 'redis'), (None, 'curl_user')])
def test_a_pod_runs_as_the_user_its_pinned_image_creates(portal: Recorder, pod: str | None, user: str) -> None:
    """The numbers a pod states are the ones the image's own user has, which owns what the image wrote for it."""
    who = AsPod.of(pod_of(portal, pod) if pod else canary_pod(portal))

    done = run_pinned(who, f'id -u {user} && id -g {user}', {})

    assert done.returncode == 0, done.stderr.decode()
    assert done.stdout.decode().split() == [str(who.user), str(who.group)]
