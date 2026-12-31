"""SplitPro, declared against mocks from its row of the single sign-on census, and its pinned image run as the pod runs it.

The server is declared with the census's `splitpro` client, since the server
is configured from it, and with a route row, image pins, ciphertexts and an
issuer of the test's own, so what is held is how the
component composes what it is handed.

Literals written here are the upstream projects' contracts: SplitPro's
environment variables and the path NextAuth sends a browser back to, which
NextAuth derives from the provider's name; the directory SplitPro writes
receipts to, `uploads` under its working directory; Next.js's response header
for its image cache; CloudNativePG's name for the Secret it generates for a
database's owner and that Secret's `uri` key, and its read-write Service's name
and port; the Kubernetes, Cilium and CloudNativePG fields; and the
sealed-secrets controller's scope annotation.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import shlex
import uuid
from collections.abc import Callable, Generator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import process_sessions
import pytest
import pytest_asyncio
from apps_splitpro import (
    CIPHERTEXT,
    CIPHERTEXT_DATA,
    CLIENT,
    DATABASE_IMAGE,
    DATABASE_WRITER_KEY,
    DATABASE_WRITER_KEY_DATA,
    DRILL_IMAGE,
    EXPOSURE,
    IMAGE,
    RECEIPTS_WRITER_KEY,
    RECEIPTS_WRITER_KEY_DATA,
)
from exposure_fronts import FRONTS
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Recorder, declaring, run_with
from node_selection import matches
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman
from pod_containers import create, joining, podman
from rendered_pods import SecretKey, container_of, environment, mounts, pod_of, the_one

from kluster import conventions
from kluster.components.apps import storage
from kluster.components.apps.splitpro import AUTH, NAMESPACE, SplitPro
from kluster.conventions.routes import Exposure
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import set_pins

pytestmark = pytest.mark.images(pinned('splitpro'), pinned('splitpro-database'))

NAMESPACE_TYPE = 'kubernetes:core/v1:Namespace'
SERVICE = 'kubernetes:core/v1:Service'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
CLUSTER = 'crds:postgresql.cnpg.io/v1:Cluster'
SCHEDULED_BACKUP = 'crds:postgresql.cnpg.io/v1:ScheduledBackup'
CRONJOB = 'kubernetes:batch/v1:CronJob'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
RECORD = 'cloudflare:index/dnsRecord:DnsRecord'


#: The portal's issuer, as the program would hand it.
ISSUER = conventions.sso.Issuer('https://auth.example.invalid')


#: The path NextAuth sends a browser back to, under its own URL: its callback
#: route and the provider's identifier, the provider's name lowercased.
UPSTREAM_CALLBACK = '/api/auth/callback/'


def declare(
    *,
    exposure: Exposure = EXPOSURE,
    client: conventions.sso.Client = CLIENT,
    auth: Ciphertext = CIPHERTEXT,
) -> SplitPro:
    return SplitPro(
        'splitpro',
        exposure=exposure,
        client=client,
        issuer=ISSUER,
        image=IMAGE,
        database_image=DATABASE_IMAGE,
        drill_image=DRILL_IMAGE,
        auth=auth,
        database_writer_key=DATABASE_WRITER_KEY,
        receipts_writer_key=RECEIPTS_WRITER_KEY,
        fronts=FRONTS,
    )


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """The server, declared from the census's client with the test's route, pins and ciphertexts."""
    monitor = await run_with(Recorder(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = declare()
    return monitor


# -- the pod ---------------------------------------------------------------------


def test_the_server_and_its_database_carry_cpu_and_memory_limits(declared: Recorder) -> None:
    """The scheduler may place either on a cloud node, where etcd shares the cores, so each is held to both (declarative/workloads.md §1)."""
    server = container_of(pod_of(declared))['resources']
    database = the_one(declared, CLUSTER)['spec']['resources']

    for resources in (server, database):
        assert {'cpu', 'memory'} <= resources['limits'].keys()
        assert {'cpu', 'memory'} <= resources['requests'].keys()


def test_the_server_listens_on_the_port_its_service_and_probes_reach(declared: Recorder) -> None:
    service = the_one(declared, SERVICE)
    pod = pod_of(declared)
    container = container_of(pod)
    (port,) = service['spec']['ports']
    named = {it['name']: it['containerPort'] for it in container['ports']}

    assert service['spec']['selector'].items() <= pod['metadata']['labels'].items()
    assert named[port['targetPort']] == port['port'] == int(environment(container)['PORT'])
    for probe in ('startupProbe', 'readinessProbe'):
        assert container[probe]['httpGet']['port'] == port['targetPort']


#: Where SplitPro writes receipts, `uploads` under its working directory,
#: which the pinned image's case holds to the image's.
RECEIPTS = '/app/uploads'


def test_the_receipts_are_on_a_claim_backed_up_as_precious_and_protected(declared: Recorder) -> None:
    """A receipt annotates an expense the database keeps as `PRECIOUS`, and is no more replaceable than the row."""
    name = storage.claim_name('uploads', 1)
    pod = pod_of(declared)
    (logical,) = [it.name for it in declared.of_type(CLAIM) if it.inputs['metadata']['name'] == name]
    source = the_one(declared, SOURCE)

    assert mounts(pod, container_of(pod))[RECEIPTS].volume['persistentVolumeClaim']['claimName'] == name
    assert source['spec']['sourcePVC'] == name
    assert source['metadata']['labels'][conventions.RETENTION_LABEL] == conventions.PRECIOUS.name
    assert declared.options_of(logical, CLAIM).protect is True


def test_the_receipts_movers_run_as_the_server_so_they_read_and_write_its_files(declared: Recorder) -> None:
    source = the_one(declared, SOURCE)

    assert (
        source['spec']['restic']['moverSecurityContext']['runAsUser']
        == pod_of(declared)['spec']['securityContext']['runAsUser']
    )


def test_the_receipts_are_backed_up_from_a_backed_namespace_with_its_writer_key(declared: Recorder) -> None:
    """The writer key `physical` mints is per backed namespace and family, so the receipts' repository is in one."""
    namespace = the_one(declared, NAMESPACE_TYPE)['metadata']['name']
    keys = [
        it.inputs
        for it in declared.of_type(SEALED_SECRET)
        if it.inputs['spec']['encryptedData'] == RECEIPTS_WRITER_KEY_DATA
    ]

    assert conventions.BackupFamily.VOLSYNC in conventions.BACKED_NAMESPACES[namespace]
    assert [key['metadata']['namespace'] for key in keys] == [namespace]


def test_the_server_writes_nothing_else_it_keeps(declared: Recorder) -> None:
    """Next.js's cache and the uploads staged in `/tmp` are rebuilt or consumed, so each is an empty directory."""
    pod = pod_of(declared)
    others = {path: it.volume for path, it in mounts(pod, container_of(pod)).items() if path != RECEIPTS}

    assert others
    assert all('emptyDir' in volume for volume in others.values()), others


# -- the database ----------------------------------------------------------------


def database(monitor: Recorder) -> dict[str, Any]:
    return the_one(monitor, CLUSTER)


def owner_and_database(monitor: Recorder) -> tuple[str, str]:
    """The owner and the database the declared cluster's bootstrap names, whichever way it bootstraps."""
    (bootstrap,) = database(monitor)['spec']['bootstrap'].values()
    return bootstrap['owner'], bootstrap['database']


def test_the_server_connects_with_the_secret_the_operator_generates_for_the_databases_owner(
    declared: Recorder,
) -> None:
    """CloudNativePG writes `<cluster>-app` for the owner the bootstrap names, with a ready connection string at `uri`."""
    cluster = database(declared)
    server = environment(container_of(pod_of(declared)))

    assert server['DATABASE_URL'] == SecretKey(f'{cluster["metadata"]["name"]}-app', 'uri')


def test_the_server_starts_after_the_database_its_connection_string_is_the_owners_of(declared: Recorder) -> None:
    """It asks its database once at its start. CloudNativePG names the Secret and the read-write Service after one cluster."""
    pod = pod_of(declared)
    cluster = environment(container_of(pod))['DATABASE_URL'].name.removesuffix('-app')
    (wait,) = pod['spec']['initContainers']

    assert wait['command'][-2:] == [f'{cluster}-rw', '5432']


def test_pg_cron_is_preloaded_into_the_database_the_server_uses_and_drilled_for(declared: Recorder) -> None:
    """`pg_cron` keeps its jobs in one database, which has to be the application's, and the drill checks it is there."""
    cluster = database(declared)
    postgresql = cluster['spec']['postgresql']
    drill = the_one(declared, CRONJOB)
    drilled = environment(container_of(drill['spec']['jobTemplate']['spec']['template']))

    assert 'pg_cron' in postgresql['shared_preload_libraries']
    assert postgresql['parameters']['cron.database_name'] == owner_and_database(declared)[1]
    assert drilled['DATABASE'] == postgresql['parameters']['cron.database_name']
    assert 'pg_cron' in drilled['EXTENSIONS'].split()


def test_the_database_is_archived_as_precious_from_a_backed_namespace_with_its_writer_key(declared: Recorder) -> None:
    """The writer key `physical` mints is per backed namespace and family, so the archive is written from one."""
    namespace = the_one(declared, NAMESPACE_TYPE)['metadata']['name']
    backup = the_one(declared, SCHEDULED_BACKUP)
    keys = [
        it.inputs
        for it in declared.of_type(SEALED_SECRET)
        if it.inputs['spec']['encryptedData'] == DATABASE_WRITER_KEY_DATA
    ]

    assert conventions.BackupFamily.BARMAN in conventions.BACKED_NAMESPACES[namespace]
    assert database(declared)['metadata']['namespace'] == namespace
    assert backup['metadata']['labels'][conventions.RETENTION_LABEL] == conventions.PRECIOUS.name
    assert [key['metadata']['namespace'] for key in keys] == [namespace]


def test_the_database_reaches_the_api_and_the_server_does_not(declared: Recorder) -> None:
    """The instances keep their cluster's status through the API; the server speaks no Kubernetes and is denied it."""
    block = the_one(declared, POLICY, 'egress-block')
    (api,) = [spec for spec in block['specs'] if denied_ports(spec) == [str(conventions.MANAGEMENT_PORTS.kubernetes)]]
    selector = api['endpointSelector']
    # A key of Cilium's may name its label's source, which the labels a pod is declared with do not.
    unsourced = {
        **selector,
        'matchExpressions': [
            {**it, 'key': it['key'].removeprefix('k8s:')} for it in selector.get('matchExpressions', [])
        ],
    }
    instance = database(declared)['spec']['inheritedMetadata']['labels']
    server = pod_of(declared)['metadata']['labels']

    assert not matches(unsourced, instance)
    assert matches(unsourced, server)
    assert pod_of(declared)['spec']['automountServiceAccountToken'] is False


def denied_ports(spec: Mapping[str, Any]) -> list[str]:
    """Every port a policy's egress deny names, in order."""
    return [port['port'] for deny in spec['egressDeny'] for to in deny.get('toPorts', []) for port in to['ports']]


# -- the client ------------------------------------------------------------------


def test_the_ported_secret_is_sealed_namespace_wide_into_the_namespace_it_was_sealed_to(declared: Recorder) -> None:
    secret = the_one(declared, SEALED_SECRET, AUTH.name)

    assert secret['metadata']['namespace'] == NAMESPACE == the_one(declared, NAMESPACE_TYPE)['metadata']['name']
    assert secret['metadata']['annotations'] == {'sealedsecrets.bitnami.com/namespace-wide': 'true'}
    assert secret['spec']['encryptedData'] == CIPHERTEXT_DATA


def test_the_session_secret_and_the_client_reach_the_server_from_the_ported_secret(declared: Recorder) -> None:
    server = environment(container_of(pod_of(declared)))

    for variable, key in (
        ('NEXTAUTH_SECRET', 'nextauth_secret'),
        ('OIDC_CLIENT_ID', 'oidc_client_id'),
        ('OIDC_CLIENT_SECRET', 'oidc_client_secret'),
    ):
        assert server[variable] == SecretKey(AUTH.name, key), variable


def test_the_server_returns_a_browser_to_an_address_the_portal_registers(declared: Recorder) -> None:
    """NextAuth builds the address from its URL and the provider's identifier, its name lowercased."""
    server = environment(container_of(pod_of(declared)))
    address = f'{server["NEXTAUTH_URL"]}{UPSTREAM_CALLBACK}{server["OIDC_NAME"].lower()}'

    assert address in conventions.sso.redirect_uris(CLIENT)


def test_the_server_discovers_the_portal_at_the_issuer_it_is_handed(declared: Recorder) -> None:
    server = environment(container_of(pod_of(declared)))

    assert server['OIDC_WELL_KNOWN_URL'] == f'{ISSUER.url}/.well-known/openid-configuration'


def test_a_client_whose_id_token_lacks_the_email_is_refused() -> None:
    """NextAuth builds the profile from the ID token alone, and the email is the only key SplitPro matches people by."""
    client = dataclasses.replace(
        CLIENT, id_token=tuple(it for it in CLIENT.id_token if it is not conventions.sso.Claim.EMAIL)
    )

    with pytest.raises(ValueError):
        _ = declare(client=client)


# -- the exposure ----------------------------------------------------------------


def test_the_route_at_the_clients_host_forwards_to_the_server_ungated(declared: Recorder) -> None:
    """The sign-in flow returns to the server with no portal session, so its route carries no gate."""
    route = the_one(declared, HTTP_ROUTE)
    service = the_one(declared, SERVICE)
    (port,) = service['spec']['ports']
    filters = [item for rule in route['spec']['rules'] for item in rule.get('filters', [])]

    assert route['spec']['hostnames'] == [f'{CLIENT.host}.{CLIENT.zone}']
    assert route['spec']['rules'][0]['backendRefs'] == [{'name': service['metadata']['name'], 'port': port['port']}]
    assert not [item for item in filters if item['type'] == 'ExtensionRef']


def test_a_held_row_publishes_no_record(declared: Recorder) -> None:
    assert not declared.of_type(RECORD)


# -- the pinned images, run as the pod runs them ----------------------------------

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_splitpro`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: Why these cases need podman.
WHY = 'the server is run from the image it is pinned to, beside the database image it is pinned with'

#: The pin each image the server is declared with stands for, so each container
#: here runs the image of the pin its declaration names.
PINS = {
    str(IMAGE): 'splitpro',
    str(DATABASE_IMAGE): 'splitpro-database',
    str(DRILL_IMAGE): 'database-restore-drill',
}

#: The stop-loss on each wait for a container to start answering: the stand-in
#: database's listener, and the server's first answer after its migrations.
READY_TIMEOUT = 60

#: The bound on each case that runs the pinned images. The first one pays for
#: both pulls and both starts, which the module's fixture makes; every case
#: then makes a few commands of its own, and the last one removes the two
#: containers. A stop-loss, which nothing asserts on.
SERVER_CASE_TIMEOUT = 2 * PULL_TIMEOUT + 2 * READY_TIMEOUT + 8 * COMMAND_TIMEOUT

#: The owner's password the stand-in database is made with, and so the
#: connection string the operator's Secret would carry for it.
PASSWORD = 'stub-owner-password'

#: The client rules of the `pg_hba.conf` CloudNativePG generates for every
#: instance (its documentation, `postgresql_conf.md`, "The `pg_hba` section"),
#: less the certificate rules, which no connection here presents a certificate
#: for: a local connection as the user the operating system names, and any
#: other with a password.
CNPG_PG_HBA = 'local all all peer\nhost all all all scram-sha-256\n'

#: What the stand-in for the stub portal's plaintext is: the ported Secret's
#: keys, each a value naming itself.
PLAINTEXT = {key: f'stub-{key}' for key in AUTH.keys}

#: A file the image serves, which Next.js optimizes on request, and which
#: stands in for a receipt's photo.
IMAGE_PATH = '/logo.png'

#: The session cookie NextAuth reads where its URL is `https`, and the
#: session the stand-in database holds under it.
SESSION_COOKIE = '__Secure-next-auth.session-token'
SESSION_TOKEN = 'stub-session-token'

#: How long one answer may take, and how long a request asked again for what
#: Next.js writes to its cache may be: a stop-loss.
ANSWER_TIMEOUT = 10

#: Asks the server, from its own container, each request a line of standard
#: input holds in JSON, in turn: a `path`, with a `cookie`, and either a `post`
#: of JSON or an `upload` of a file of the container's under the form field
#: SplitPro's upload route reads. A request is asked again while no answer comes whole, or while the
#: answer's cache header is not the `cache` it names, until `within` seconds
#: have passed; the last answer stands. It is one line: the request's `mark`,
#: the status, the content type, the cache header, the body's length and a
#: text body. The status is 0 where no answer came whole, and the body is the
#: reason.
ASK = f"""
const ask = async ({{path, cookie, post, upload, cache, within}}) => {{
  const until = Date.now() + within * 1000;
  const init = {{headers: cookie ? {{cookie}} : {{}}}};
  if (post) {{
    Object.assign(init, {{method: 'POST', body: JSON.stringify(post)}});
    init.headers['content-type'] = 'application/json';
  }}
  if (upload) {{
    const form = new FormData();
    form.append('file', new Blob([require('fs').readFileSync(upload)], {{type: 'image/png'}}), 'receipt.png');
    Object.assign(init, {{method: 'POST', body: form}});
  }}
  for (;;) {{
    let answer;
    try {{
      const signal = AbortSignal.timeout({ANSWER_TIMEOUT * 1000});
      const response = await fetch(`http://127.0.0.1:3000${{path}}`, {{...init, signal}});
      const kind = response.headers.get('content-type') ?? '';
      const body = Buffer.from(await response.arrayBuffer());
      answer = {{
        status: response.status, kind, cache: response.headers.get('x-nextjs-cache') ?? '', length: body.length,
        body: kind.startsWith('image/') ? '' : body.toString(),
      }};
    }} catch (error) {{
      answer = {{status: 0, kind: '', cache: '', length: 0, body: `${{error}}: ${{error.cause}}`}};
    }}
    if ((answer.status && (!cache || answer.cache === cache)) || Date.now() >= until) return answer;
    await new Promise((resume) => setTimeout(resume, 100));
  }}
}};
(async () => {{
  for await (const line of require('readline').createInterface({{input: process.stdin}})) {{
    const {{mark, ...request}} = JSON.parse(line);
    console.log(JSON.stringify({{mark, ...await ask(request)}}));
  }}
}})();
"""


def application_sql(owner: str) -> list[str]:
    """What a superuser runs in the application's database ahead of the server's first start, which its archive then holds.

    `pg_cron` created, which SplitPro's migration otherwise creates as the
    owner, and `pg_cron` refuses to anyone but a superuser; and the owner
    allowed the foreign key its schema puts on the jobs, to read and clear
    their runs, and to change a job's schedule.
    """
    return [
        'CREATE EXTENSION IF NOT EXISTS pg_cron;',
        f'GRANT USAGE ON SCHEMA cron TO {owner};',
        f'GRANT SELECT, INSERT, UPDATE, DELETE, REFERENCES ON cron.job TO {owner};',
        f'GRANT SELECT, DELETE ON cron.job_run_details TO {owner};',
        f'GRANT EXECUTE ON FUNCTION cron.alter_job TO {owner};',
    ]


def owner_sql(monitor: Recorder) -> list[str]:
    """What makes the owner: its bootstrap, which lets it log in, and then the operator, by the role the cluster declares.

    The operator takes the login away from a role that does not state it.
    """
    owner, _ = owner_and_database(monitor)
    statements = [f'CREATE ROLE {owner} LOGIN PASSWORD {PASSWORD!r}']
    for role in database(monitor)['spec'].get('managed', {}).get('roles', []):
        if role['name'] == owner:
            statements.append(f'ALTER ROLE {owner} {"LOGIN" if role.get("login") else "NOLOGIN"}')
            statements.extend(f'GRANT {group} TO {owner}' for group in role.get('inRoles', []))
    return statements


def stand_in_database(monitor: Recorder) -> str:
    """The database the server is pointed at: one of the declared database's shape, from an empty data directory.

    It has the owner, the database and the settings the declared cluster
    names, the owner as the operator makes it (`owner_sql`), and what the
    superuser ran there (`application_sql`), without which the server's
    migration cannot create `pg_cron` and the server never answers.
    `pg_cron`'s preload and its settings are the declared cluster's, under
    CloudNativePG's client rules, so a setting that puts the extension's jobs
    in another database stops `CREATE EXTENSION` here, and one that leaves a
    job to connect fails the job. It listens on the loopback only once it is
    made.
    """
    owner, name = owner_and_database(monitor)
    postgresql = database(monitor)['spec']['postgresql']
    settings = [
        f'shared_preload_libraries={",".join(postgresql["shared_preload_libraries"])}',
        *(f'{key}={setting}' for key, setting in postgresql['parameters'].items()),
        'unix_socket_directories=/tmp',
    ]
    options = ' '.join(f'-c {shlex.quote(setting)}' for setting in settings)
    psql = 'psql -h /tmp -U postgres -v ON_ERROR_STOP=1 -q'
    return '\n'.join([
        'set -e',
        'export PATH="$(echo /usr/lib/postgresql/*/bin):$PATH"',
        'initdb -D /tmp/data -U postgres --auth=trust >/dev/null',
        f'printf %s {shlex.quote(CNPG_PG_HBA)} > /tmp/data/pg_hba.conf',
        f'pg_ctl -D /tmp/data -w -o {shlex.quote(f"{options} -c listen_addresses=")} start >/dev/null',
        *(f'{psql} -c {shlex.quote(statement)}' for statement in owner_sql(monitor)),
        f'{psql} -c {shlex.quote(f"CREATE DATABASE {name} OWNER {owner}")}',
        *(f'{psql} -d {name} -c {shlex.quote(statement)}' for statement in application_sql(owner)),
        'pg_ctl -D /tmp/data -w stop >/dev/null',
        f'exec postgres -D /tmp/data {options} -c listen_addresses=127.0.0.1',
    ])  # fmt: skip


def secrets(monitor: Recorder) -> dict[SecretKey, str]:
    """The plaintext of each Secret key the server reads: the stub's, and the stand-in database's."""
    owner, name = owner_and_database(monitor)
    return {
        **{SecretKey(AUTH.name, key): plain for key, plain in PLAINTEXT.items()},
        SecretKey(f'{database(monitor)["metadata"]["name"]}-app', 'uri'): (
            f'postgresql://{owner}:{PASSWORD}@127.0.0.1:5432/{name}'
        ),
    }


@dataclass(frozen=True)
class Answer:
    """What the server answered a request: `ASK` says what each field is."""

    status: int
    kind: str
    cache: str
    length: int
    body: str


@dataclass(frozen=True)
class Running:
    """The pinned server as it runs beside its stand-in database: the command that asks it, what runs SQL there, the working directory."""

    server: str
    asking: process_sessions.Command
    sql: Callable[..., str]
    workdir: str

    def ask(
        self,
        path: str,
        *,
        cookie: str = '',
        post: Mapping[str, Any] | None = None,
        upload: str = '',
        cache: str = '',
        within: int = 0,
    ) -> Answer:
        """The server's answer to one request, asked by the one `podman exec` every request goes through (`ASK`).

        The answer is the line that carries the request's own mark, so one a
        case left unread is never taken for another's.
        """
        assert self.asking.stdin is not None and self.asking.stdout is not None
        mark = uuid.uuid4().hex
        request = {
            'mark': mark, 'path': path, 'cookie': cookie, 'post': post, 'upload': upload, 'cache': cache, 'within': within,
        }  # fmt: skip
        # A command that has ended reads nothing and has no answer to read.
        with suppress(BrokenPipeError):
            _ = self.asking.stdin.write(f'{json.dumps(request)}\n')
            self.asking.stdin.flush()
        for line in self.asking.stdout:
            answer = json.loads(line)
            if answer.pop('mark') == mark:
                return Answer(**answer)
        # The server's last words, where it is still there to give them:
        # a server that exited is gone with its `--rm`.
        logs = process_sessions.run(['podman', 'logs', self.server], timeout=COMMAND_TIMEOUT)
        said = (logs.stdout + logs.stderr).decode(errors='replace')[-4000:]
        pytest.fail(f'what asks the server ended before it answered {path}:\n{said}')


@pytest.fixture(scope='module')
def running(declared: Recorder) -> Generator[Running]:
    """The pinned server, run as the pod runs it beside a database of the pinned database image."""
    require_podman(WHY)
    run = uuid.uuid4().hex[:12]
    stand_in, server = (f'kluster-test-splitpro-{role}-{run}' for role in ('database', 'server'))
    owner, name = owner_and_database(declared)
    pod = pod_of(declared)
    server_image = pulled(pinned(PINS[container_of(pod)['image']]))
    database_image = pulled(pinned(PINS[database(declared)['spec']['imageName']]))

    def sql(statement: str, *, as_owner: bool = False) -> str:
        """`statement`'s rows in the application's database, as the superuser or, over TCP, as the owner."""
        who = ['--env', f'PGPASSWORD={PASSWORD}'] if as_owner else []
        where = ['-h', '127.0.0.1', '-U', owner] if as_owner else ['-h', '/tmp', '-U', 'postgres']
        return podman(
            'exec', *who, stand_in, 'psql', *where, '-d', name, '-v', 'ON_ERROR_STOP=1', '-qAt', '-c', statement
        )

    with process_sessions.removing(server, stand_in, timeout=COMMAND_TIMEOUT):
        _ = podman(
            'create', '--rm', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}', process_sessions.LOG_TO_FILE,
            f'--name={stand_in}', database_image, 'bash', '-c', stand_in_database(declared),
        )  # fmt: skip
        _ = podman('start', stand_in)
        # Waits on the stand-in's listener, which opens once it is made.
        _ = podman(
            'exec', stand_in, 'bash', '-c', 'until pg_isready -q -h 127.0.0.1; do sleep 0.2; done',
            timeout=READY_TIMEOUT,
        )  # fmt: skip
        create(
            server_image,
            pod,
            container_of(pod),
            name=server,
            label=LABEL,
            network=joining(stand_in),
            secrets=secrets(declared),
        )
        _ = podman('start', server)
        workdir = podman('image', 'inspect', '--format', '{{.Config.WorkingDir}}', server_image).strip()
        with process_sessions.started(
            ['podman', 'exec', '--interactive', server, 'node', '-e', ASK],
            stdin=process_sessions.PIPE,
            stdout=process_sessions.PIPE,
            text=True,
        ) as asking:
            asked = Running(server, asking, sql, workdir)
            # The server answers once its migrations have run, and its probes
            # hold the pod to what it answers here.
            for probe in ('startupProbe', 'readinessProbe'):
                ready = asked.ask(container_of(pod)[probe]['httpGet']['path'], within=READY_TIMEOUT)
                assert ready.status == 200, (probe, ready)
            yield asked


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_the_pinned_server_signs_in_through_the_portal_alone_returning_where_the_census_registers(
    running: Running,
) -> None:
    """The server, run on its pod's environment, answers on its pod's loopback and registers one provider, the portal.

    No other provider means no sign-in that skips the portal's policy, and
    the address it sends a browser back to is one the row registers.
    """
    answer = running.ask('/api/auth/providers')
    providers = json.loads(answer.body)

    assert answer.status == 200
    (provider,) = providers.values()
    assert provider['callbackUrl'] in conventions.sso.redirect_uris(CLIENT)


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_the_pinned_server_keeps_its_image_cache_on_a_read_only_root(running: Running) -> None:
    """Next.js writes optimized images under its cache, so a repeated request is answered from it."""
    path = f'/_next/image?url={IMAGE_PATH.replace("/", "%2F")}&w=64&q=75'
    # Next.js writes the cache after it answers, so a request soon after the
    # first one can still miss.
    answer = running.ask(path, cache='HIT', within=ANSWER_TIMEOUT)

    assert (answer.status, answer.cache) == (200, 'HIT'), answer


@pytest.fixture(scope='module')
def member(running: Running) -> str:
    """The cookie of a member who has signed in."""
    _ = running.sql(
        """WITH "user" AS (INSERT INTO "User" (name, email) VALUES ('Member', 'member@example.invalid') RETURNING id) """
        'INSERT INTO "Session" (id, "sessionToken", "userId", expires) '
        f"SELECT 'stub-session', '{SESSION_TOKEN}', id, now() + interval '1 day' FROM \"user\""
    )
    return f'{SESSION_COOKIE}={SESSION_TOKEN}'


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_a_receipt_uploaded_to_the_pinned_server_is_read_back(running: Running, member: str) -> None:
    """A signed-in user's receipt is staged in `/tmp`, resized into the receipts directory and served back from it."""
    uploaded = running.ask('/api/v1/upload', cookie=member, upload=f'{running.workdir}/public{IMAGE_PATH}')
    assert uploaded.status == 200, uploaded.body
    served = running.ask(f'/api/files/{json.loads(uploaded.body)["key"]}', cookie=member)

    assert served.status == 200
    assert served.kind == 'image/webp'
    assert served.length > 0


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_the_receipts_directory_is_the_one_the_pinned_server_writes_to(declared: Recorder, running: Running) -> None:
    """SplitPro writes receipts to `uploads` under its working directory, which is the image's, and the claim is there."""
    pod = pod_of(declared)

    assert f'{running.workdir}/uploads' == RECEIPTS
    assert 'persistentVolumeClaim' in mounts(pod, container_of(pod))[RECEIPTS].volume


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_a_job_the_owner_schedules_runs_under_the_operators_client_rules(running: Running) -> None:
    """`pg_cron` runs the owner's job, where CloudNativePG's `pg_hba` admits a job's own connection only with a password.

    SplitPro's recurring expenses are such jobs. The job runs every second,
    and the wait is for its first run to finish, either way.
    """
    _ = running.sql('CREATE TABLE cron_probe (at timestamptz)', as_owner=True)
    job = running.sql(
        "SELECT cron.schedule('kluster-probe', '1 seconds', 'INSERT INTO cron_probe VALUES (now())')", as_owner=True
    )
    finished = f"SELECT status, return_message FROM cron.job_run_details WHERE jobid = {int(job)} AND status IN ('succeeded', 'failed') ORDER BY runid LIMIT 1"
    try:
        _ = running.sql(
            # Bounded inside the server as well, so the wait ends there too
            # when the exec's stop-loss ends the client.
            f"SET statement_timeout = '{COMMAND_TIMEOUT - 5}s'; "
            f'DO $$ BEGIN WHILE NOT EXISTS ({finished}) LOOP PERFORM pg_sleep(0.2); END LOOP; END $$',
            as_owner=True,
        )
        status = running.sql(finished, as_owner=True)
    finally:
        _ = running.sql("SELECT cron.unschedule('kluster-probe')", as_owner=True)

    assert status.split('|')[0] == 'succeeded', status


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_a_monthly_expense_is_due_as_the_first_begins_in_the_databases_time_zone(
    declared: Recorder, running: Running, member: str
) -> None:
    """The server, connected as the owner, says when a rule for the first comes due, by the zone the jobs run in."""
    rule = json.dumps({'json': {'cronExpression': '0 0 1 * *'}})
    answer = running.ask(f'/api/trpc/expense.getRecurrencePreview?input={quote(rule)}', cookie=member)
    assert answer.status == 200, answer.body
    due = dt.datetime.fromisoformat(json.loads(answer.body)['result']['data']['json']['nextRun'])
    zone = ZoneInfo(database(declared)['spec']['postgresql']['parameters']['cron.timezone'])

    assert (due.astimezone(zone).day, due.astimezone(zone).time()) == (1, dt.time())


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_a_member_changes_the_day_of_a_recurring_expense(running: Running, member: str) -> None:
    """The change goes through `cron.alter_job`, which `pg_cron` lets no role call that a superuser has not let."""
    recurrence = running.sql(
        """WITH job AS (SELECT cron.schedule('0 0 1 * *', 'SELECT 1') AS id), """
        """recurring AS (INSERT INTO "ExpenseRecurrence" ("jobId") SELECT id FROM job RETURNING id), """
        """expense AS (INSERT INTO "Expense" (name, category, amount, currency, "splitType", "paidBy", "addedBy", "updatedAt", "recurrenceId") """
        """SELECT 'Rent', 'general', 100, 'USD', 'EQUAL', "User".id, "User".id, now(), recurring.id FROM recurring, "User" RETURNING *) """
        'INSERT INTO "ExpenseParticipant" ("expenseId", "userId", amount) SELECT id, "paidBy", 0 FROM expense '
        'RETURNING (SELECT "recurrenceId" FROM expense)',
        as_owner=True,
    )
    change = {'json': {'recurrenceId': int(recurrence), 'cronExpression': '0 0 15 * *'}}

    answer = running.ask('/api/trpc/expense.updateRecurrence', cookie=member, post=change)

    assert answer.status == 200, answer.body
    schedule = running.sql(
        f'SELECT schedule FROM cron.job JOIN "ExpenseRecurrence" ON "jobId" = jobid WHERE id = {int(recurrence)}'
    )
    assert schedule.split()[2] == '15'
