"""The Matrix homeserver, declared against mocks from its row of the single sign-on census.

The homeserver is declared with the census's `matrix` client, since the server
is configured from it, and with a route row, an image pin, ciphertexts and an
issuer of the test's own, so what is held is how the component composes what
it is handed. Its configuration is the one the declared ConfigMap carries,
read as TOML, as continuwuity reads it.

Literals written here are the upstream projects' contracts: continuwuity's
configuration keys, the path it sends a browser back to after a sign-in and
its health endpoint, figment's reading of an environment variable's value, the
Matrix delegation documents' keys, the Kubernetes and Cilium fields, the
kubelet's expansion of `$(VAR)` and its layout of a Secret's files, and the
sealed-secrets controller's scope annotations.
"""

from __future__ import annotations

import dataclasses
import html
import json
import re
import tomllib
import urllib.parse
import uuid
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import process_sessions
import pytest
import pytest_asyncio
import sso_portal
from apps_matrix import CIPHERTEXT, CIPHERTEXT_DATA, CLIENT, EXPOSURE, IMAGE, WRITER_KEY, WRITER_KEY_DATA
from exposure_fronts import FRONTS
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Autonaming, Recorder, declaring, run_with
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, pinned, pulled, require_podman
from pod_containers import Placed, create, joining, lay_in, podman
from pulumi import runtime
from rendered_pods import DEPLOYMENT, SecretKey, config_files, container_of, environment, mounts, pod_of, the_one

from kluster import conventions
from kluster.components.apps.matrix import NAMESPACE, OIDC, Matrix, delegation, server_configuration
from kluster.components.apps.storage import claim_name
from kluster.conventions.routes import Exposure
from kluster.lib.versions import set_pins

pytestmark = pytest.mark.images(pinned('matrix'), pinned('static-site'))

NAMESPACE_TYPE = 'kubernetes:core/v1:Namespace'
SERVICE = 'kubernetes:core/v1:Service'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
RECORD = 'cloudflare:index/dnsRecord:DnsRecord'
PASSWORD = 'random:index/randomPassword:RandomPassword'

#: The server's Deployment, which the run declares beside the portal's stand-in's.
SERVER = 'matrix'

#: The path continuwuity sends a browser back to after the portal's sign-in,
#: under its base URL: its route prefix and the OIDC completion route
#: (`src/service/oidc/mod.rs` at v26.11.1).
UPSTREAM_REDIRECT_PATH = '/_continuwuity/oidc/complete'


#: The portal's issuer, as the program would hand it: where the stub issuer
#: listens beside the server when a case runs the pinned image.
ISSUER = 'http://127.0.0.1:8080'


class Generating(Autonaming):
    """A monitor that answers a password's `result` as the random provider would, and names an object given none as the provider does."""

    def computed(self, args: runtime.MockResourceArgs) -> dict[str, Any]:
        outputs = super().computed(args)
        return {**outputs, 'result': 'generated-in-state'} if args.typ == PASSWORD else outputs


def declare(*, exposure: Exposure = EXPOSURE, client: conventions.sso.Client = CLIENT) -> Matrix:
    return Matrix(
        'matrix',
        exposure=exposure,
        client=client,
        portal=sso_portal.portal(conventions.sso.Issuer(ISSUER)),
        image=IMAGE,
        oidc=CIPHERTEXT,
        writer_key=WRITER_KEY,
        fronts=FRONTS,
    )


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def homeserver() -> Recorder:
    """The homeserver, declared from the census's client with the test's route, pin and ciphertexts."""
    monitor = await run_with(Generating(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = declare()
    return monitor


def configuration(monitor: Recorder) -> dict[str, Any]:
    """The configuration continuwuity reads: the file `CONTINUWUITY_CONFIG` names, as its ConfigMap carries it."""
    pod = pod_of(monitor, SERVER)
    server = container_of(pod)
    path = environment(server)['CONTINUWUITY_CONFIG']
    return tomllib.loads(config_files(monitor, pod, server)[path])['global']


def oidc_config(monitor: Recorder) -> dict[str, Any]:
    return configuration(monitor)['oauth']['oidc']


# -- the pod ---------------------------------------------------------------------


def test_the_server_runs_the_image_it_is_handed(homeserver: Recorder) -> None:
    assert container_of(pod_of(homeserver, SERVER))['image'] == str(IMAGE)


def test_the_server_carries_cpu_and_memory_limits(homeserver: Recorder) -> None:
    """The scheduler may place it on a cloud node, where etcd shares the cores, so it is held to both (declarative/workloads.md §1)."""
    resources = container_of(pod_of(homeserver, SERVER))['resources']

    assert {'cpu', 'memory'} <= resources['limits'].keys()
    assert {'cpu', 'memory'} <= resources['requests'].keys()


def test_one_server_holds_the_database_at_a_time(homeserver: Recorder) -> None:
    """The old pod stops before the new one starts, so two servers never open the one database."""
    spec = the_one(homeserver, DEPLOYMENT, SERVER)['spec']

    assert spec['replicas'] == 1
    assert spec['strategy'] == {'type': 'Recreate'}


def test_the_server_listens_on_the_port_its_service_and_probes_reach(homeserver: Recorder) -> None:
    service = the_one(homeserver, SERVICE)
    pod = pod_of(homeserver, SERVER)
    container = container_of(pod)
    (port,) = service['spec']['ports']
    named = {it['name']: it['containerPort'] for it in container['ports']}

    assert service['spec']['selector'].items() <= pod['metadata']['labels'].items()
    assert named[port['targetPort']] == port['port'] == configuration(homeserver)['port']
    assert configuration(homeserver)['address'] == '0.0.0.0'
    for probe in ('startupProbe', 'readinessProbe'):
        assert container[probe]['httpGet'] == {'path': '/_matrix/federation/v1/version', 'port': port['targetPort']}


# -- the claim -------------------------------------------------------------------


def test_the_database_is_on_the_claim_backed_up_as_precious_and_protected(homeserver: Recorder) -> None:
    """The database path is the claim's mount, and the claim is backed up under `PRECIOUS` and protected (rfc-008 §4.2)."""
    name = claim_name('data', 1)
    (logical,) = [it.name for it in homeserver.of_type(CLAIM) if it.inputs['metadata']['name'] == name]
    pod = pod_of(homeserver, SERVER)
    volume = mounts(pod, container_of(pod))[configuration(homeserver)['database_path']].volume
    source = the_one(homeserver, SOURCE)

    assert volume['persistentVolumeClaim']['claimName'] == name
    assert source['spec']['sourcePVC'] == name
    assert source['metadata']['labels'][conventions.RETENTION_LABEL] == conventions.PRECIOUS.name
    assert homeserver.options_of(logical, CLAIM).protect is True


def test_the_claims_movers_run_as_the_server_so_they_read_and_write_its_files(homeserver: Recorder) -> None:
    source = the_one(homeserver, SOURCE)
    user = pod_of(homeserver, SERVER)['spec']['securityContext']['runAsUser']

    assert source['spec']['restic']['moverSecurityContext']['runAsUser'] == user


def test_the_namespace_is_one_whose_backups_the_bucket_holds_and_its_writer_key_backs_the_claim(
    homeserver: Recorder,
) -> None:
    """The writer key `physical` mints is per backed namespace, so the claim's repository is in one."""
    namespace = the_one(homeserver, NAMESPACE_TYPE)['metadata']['name']
    repository = the_one(homeserver, SEALED_SECRET, 'data')

    assert conventions.BackupFamily.VOLSYNC in conventions.BACKED_NAMESPACES[namespace]
    assert repository['metadata']['namespace'] == namespace
    assert repository['spec']['encryptedData'] == WRITER_KEY_DATA


# -- the client ------------------------------------------------------------------


def test_the_client_secret_is_ported_namespace_wide_into_the_namespace_it_was_sealed_to(homeserver: Recorder) -> None:
    secret = the_one(homeserver, SEALED_SECRET, OIDC.name)

    assert secret['metadata']['namespace'] == NAMESPACE == the_one(homeserver, NAMESPACE_TYPE)['metadata']['name']
    assert secret['metadata']['annotations'] == {'sealedsecrets.bitnami.com/namespace-wide': 'true'}
    assert secret['spec']['encryptedData'] == CIPHERTEXT_DATA


def test_the_client_secret_is_the_file_the_configuration_names_readable_by_the_pods_group_alone(
    homeserver: Recorder,
) -> None:
    """continuwuity reads the secret from `client_secret_file`; the kubelet writes it as root, in the pod's `fsGroup`."""
    path = oidc_config(homeserver)['client_secret_file']
    directory, file = path.rsplit('/', 1)
    pod = pod_of(homeserver, SERVER)
    volume = mounts(pod, container_of(pod))[directory].volume
    context = pod['spec']['securityContext']
    mode = int(volume['secret']['defaultMode'])

    assert 'client_secret' not in oidc_config(homeserver)
    assert volume['secret']['secretName'] == OIDC.name
    assert volume['secret']['items'] == [{'key': 'oidc_client_secret', 'path': file}]
    assert int(context['fsGroup']) == int(context['runAsGroup'])
    assert mode & 0o040, f'mode {mode:o}'
    assert not mode & 0o004, f'mode {mode:o} lets every user read the secret'


def test_the_client_identifier_reaches_the_server_as_a_string_from_the_ported_secret(homeserver: Recorder) -> None:
    """figment reads `CONTINUWUITY_OAUTH__OIDC__CLIENT_ID` as `oauth.oidc.client_id`, and as a string only when quoted.

    Unquoted, an identifier of digits would be read as a number and refused
    where the configuration wants a string. The kubelet expands `$(NAME)` from
    a variable defined above it in the list.
    """
    identifier = 'CONTINUWUITY_OAUTH__OIDC__CLIENT_ID'
    variables = environment(container_of(pod_of(homeserver, SERVER)))
    names = list(variables)
    quoted = re.fullmatch(r'"\$\((\w+)\)"', variables[identifier])
    assert quoted is not None, variables[identifier]
    (referenced,) = quoted.groups()

    assert names.index(referenced) < names.index(identifier)
    assert variables[referenced] == SecretKey(OIDC.name, 'oidc_client_id')
    assert 'client_id' not in oidc_config(homeserver)


def test_the_server_asks_for_the_clients_scopes(homeserver: Recorder) -> None:
    """continuwuity always asks for `openid` and adds `additional_scopes`, which together are the client's."""
    assert {conventions.sso.Scope.OPENID.value, *oidc_config(homeserver)['additional_scopes']} == {
        s.value for s in CLIENT.scopes
    }


def test_every_claim_the_server_reads_is_one_the_portal_puts_in_its_id_token(homeserver: Recorder) -> None:
    oidc = oidc_config(homeserver)
    read = {oidc['preferred_username_claim'], oidc['email_claim'], *oidc['profile_key_map'].values()}

    assert oidc['prompt_for_localpart'] is False
    assert read <= {claim.value for claim in CLIENT.id_token}


def test_the_server_returns_a_browser_to_an_address_the_portal_registers(homeserver: Recorder) -> None:
    """continuwuity builds the address from its base URL and the path upstream fixes."""
    base_url = configuration(homeserver)['well_known']['client']

    assert f'{base_url.rstrip("/")}{UPSTREAM_REDIRECT_PATH}' in conventions.sso.redirect_uris(CLIENT)


def test_the_server_discovers_the_portal_at_the_issuer_it_is_handed(homeserver: Recorder) -> None:
    assert oidc_config(homeserver)['discovery_url'] == ISSUER


def test_the_server_starts_after_the_document_it_discovers_the_portal_from(homeserver: Recorder) -> None:
    """It exits at its start where it cannot fetch the document, which it looks for under its `discovery_url`."""
    (wait,) = pod_of(homeserver, SERVER)['spec']['initContainers']

    assert wait['command'][-1] == f'{oidc_config(homeserver)["discovery_url"]}/.well-known/openid-configuration'


@pytest.mark.asyncio
async def test_a_client_whose_id_token_lacks_the_localpart_is_refused() -> None:
    """Without the claim, continuwuity fails every sign-in, since it asks for no localpart."""
    client = dataclasses.replace(
        CLIENT, id_token=tuple(it for it in CLIENT.id_token if it is not conventions.sso.Claim.PREFERRED_USERNAME)
    )

    _ = await run_with(Generating(), stack='apps')
    async with declaring():
        with pytest.raises(ValueError):
            _ = declare(client=client)


def test_a_client_whose_id_token_lacks_the_email_is_accepted() -> None:
    """continuwuity attaches an address where the claim is present, and signs in without it."""
    client = dataclasses.replace(
        CLIENT, id_token=tuple(it for it in CLIENT.id_token if it is not conventions.sso.Claim.EMAIL)
    )

    _ = server_configuration(client, issuer=ISSUER)


def test_every_administrator_is_a_user_of_the_server(homeserver: Recorder) -> None:
    """An administrator is named by a Matrix user ID, whose server part is the server's own name."""
    config = configuration(homeserver)

    assert config['admins_list']
    for user in config['admins_list']:
        localpart, _, server = user.removeprefix('@').partition(':')
        assert user.startswith('@') and localpart, user
        assert server == config['server_name'], user


# -- the exposure ----------------------------------------------------------------


def test_the_route_at_the_clients_host_forwards_to_the_server_ungated(homeserver: Recorder) -> None:
    """Federation and the sign-in flow reach the server with no portal session, so its route carries no gate."""
    route = the_one(homeserver, HTTP_ROUTE)
    service = the_one(homeserver, SERVICE)
    (port,) = service['spec']['ports']
    filters = [item for rule in route['spec']['rules'] for item in rule.get('filters', [])]

    assert route['spec']['hostnames'] == [f'{CLIENT.host}.{CLIENT.zone}']
    assert route['spec']['rules'][0]['backendRefs'] == [{'name': service['metadata']['name'], 'port': port['port']}]
    assert not [item for item in filters if item['type'] == 'ExtensionRef']


def test_a_held_row_publishes_no_record(homeserver: Recorder) -> None:
    assert not homeserver.of_type(RECORD)


def test_the_delegation_and_the_servers_own_well_known_name_the_host_its_route_serves(homeserver: Recorder) -> None:
    """The apex's documents and the server's agree, and name the host the route answers at, on 443."""
    route = the_one(homeserver, HTTP_ROUTE)
    (host,) = route['spec']['hostnames']
    documents = {path: json.loads(body) for path, body in delegation(CLIENT).items()}
    well_known = configuration(homeserver)['well_known']

    assert documents['/.well-known/matrix/server'] == {'m.server': f'{host}:443'} == {'m.server': well_known['server']}
    assert documents['/.well-known/matrix/client'] == {'m.homeserver': {'base_url': well_known['client']}}
    assert well_known['client'] == f'https://{host}'


# -- the pinned images, run as the pod runs them ----------------------------------

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_matrix`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: Why these cases need podman.
WHY = 'the server is run from the image it is pinned to with it'

#: The plaintext the stub hands the server in the ported Secret's place: an
#: identifier of digits, which figment reads as a number unless it is quoted.
PLAINTEXT = {'oidc_client_id': '1234567890', 'oidc_client_secret': 'stub-client-secret'}

#: The stub issuer's static server, which serves the discovery document and the
#: key set as JSON at `ISSUER`.
STUB_CONFIGURATION = """server {
    listen 8080;
    root /srv/issuer;
    default_type application/json;
}
"""

#: The stub issuer's image: the static site's stock server.
STATIC_SERVER = 'static-site'


def server_files(monitor: Recorder) -> dict[str, str | Placed]:
    """The configuration and the client's secret, where the pod mounts them and as the kubelet writes them."""
    pod = pod_of(monitor, SERVER)
    server = container_of(pod)
    secret_file = oidc_config(monitor)['client_secret_file']
    secret = mounts(pod, server)[secret_file.rsplit('/', 1)[0]].volume['secret']
    return {
        **config_files(monitor, pod, server),
        secret_file: Placed(
            PLAINTEXT['oidc_client_secret'],
            mode=int(secret['defaultMode']),
            group=int(pod['spec']['securityContext']['fsGroup']),
        ),
        # The kubelet writes one into every pod; the server reads it at its start.
        '/etc/resolv.conf': 'nameserver 127.0.0.1\n',
    }


def issuer_files() -> dict[str, str]:
    discovery = {
        'issuer': ISSUER,
        'authorization_endpoint': f'{ISSUER}/authorize',
        'token_endpoint': f'{ISSUER}/token',
        'jwks_uri': f'{ISSUER}/jwks',
        'response_types_supported': ['code'],
        'subject_types_supported': ['public'],
        'id_token_signing_alg_values_supported': ['RS256'],
    }
    return {
        '/etc/nginx/conf.d/default.conf': STUB_CONFIGURATION,
        '/srv/issuer/.well-known/openid-configuration': json.dumps(discovery),
        '/srv/issuer/jwks': json.dumps({'keys': []}),
    }


type Ask = Callable[..., str]


@pytest.fixture(scope='module')
def ask(homeserver: Recorder) -> Generator[Ask]:
    """The pinned server, run as the pod runs it beside a stub issuer: the call asks it by `curl`, with the arguments it is given."""
    require_podman(WHY)
    server_image = pulled(pinned('matrix'))
    stub_image = pulled(pinned(STATIC_SERVER))
    pod = pod_of(homeserver, SERVER)
    run = uuid.uuid4().hex[:12]
    stub, server = (f'kluster-test-matrix-{role}-{run}' for role in ('issuer', 'server'))

    def curl(*arguments: str) -> str:
        """What the stub's `curl` prints, from the network the server shares."""
        return podman('exec', stub, 'curl', '--silent', *arguments)

    # Asked again while what it asks is not yet listening, a stop-loss on its
    # start. An empty reply is not asked again.
    started = ('--fail', '--retry', '20', '--retry-connrefused', '--retry-delay', '1')

    with process_sessions.removing(server, stub, timeout=COMMAND_TIMEOUT):
        _ = podman(
            'create', '--rm', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}', process_sessions.LOG_TO_FILE,
            f'--name={stub}', '--network=none', stub_image,
        )  # fmt: skip
        lay_in(stub, issuer_files())
        _ = podman('start', stub)
        # The server fetches this document once, at its start, and exits where
        # the fetch fails. It listens before it exits, so it can answer the
        # version request and then close the login page's connection with no
        # reply. With the issuer up, it holds the login page until it has the
        # document, so its listener is all that is left to wait for.
        _ = curl(*started, f'{ISSUER}/.well-known/openid-configuration')
        create(
            server_image,
            pod,
            container_of(pod),
            name=server,
            label=LABEL,
            network=joining(stub),
            files=server_files(homeserver),
            secrets={SecretKey(OIDC.name, key): plain for key, plain in PLAINTEXT.items()},
        )
        _ = podman('start', server)
        _ = curl(*started, 'http://127.0.0.1:8008/_matrix/federation/v1/version')
        yield curl


def test_the_pinned_server_starts_and_signs_in_through_the_issuer_as_the_census_registers_it(ask: Ask) -> None:
    """The pinned image answers, and sends a browser to the portal as the row says.

    The authorization URL its login page links to carries the identifier as
    the ported Secret holds it, unquoted, and the row's redirect address and
    scopes, which holds the quoting, `client_secret_file`, the read-only root
    and the redirect against continuwuity itself.
    """
    version = ask('--fail', 'http://127.0.0.1:8008/_matrix/federation/v1/version')
    page = ask('--fail', 'http://127.0.0.1:8008/_continuwuity/account/login')

    links = [html.unescape(it) for it in re.findall(r'href="([^"]*)"', page) if html.unescape(it).startswith(ISSUER)]
    (authorization,) = links
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(authorization).query)
    assert 'server' in json.loads(version)
    assert authorization.startswith(f'{ISSUER}/authorize?')
    assert query['client_id'] == [PLAINTEXT['oidc_client_id']]
    assert query['redirect_uri'][0] in conventions.sso.redirect_uris(CLIENT)
    assert set(query['scope'][0].split()) == {scope.value for scope in CLIENT.scopes}


def test_a_client_that_spends_its_requests_leaves_another_clients(ask: Ask) -> None:
    """The pinned server counts requests with no session by the client's address, which Cloudflare names in `CF-Connecting-IP`.

    Counted by the connection's, which is the proxy's for every client, one
    client's requests would be refused for another's. The server gives an
    address back one every two seconds, so the first client asks for many
    more than its 30.
    """

    def statuses(address: str, count: int) -> set[str]:
        printed = ask(
            '--output', '/dev/null', '--write-out', '%{http_code}\n', '--header', f'CF-Connecting-IP: {address}',
            f'http://127.0.0.1:8008/_matrix/client/v3/login?n=[1-{count}]',
        )  # fmt: skip
        return set(printed.split())

    assert '429' in statuses('192.0.2.1', 200)
    assert '429' not in statuses('192.0.2.2', 1)
