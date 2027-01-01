"""qBittorrent and seedwatch, declared against mocks, the settings merge run over profiles, and both run as their pods run them.

Every row here is the test's own: the page's route on `internet` and on `lan`
with the server's API beside it, at the host its client of the portal has, a
peer port through the site's forward, and seedwatch's gated home route. So are
the pins, the writer key, the API key's ciphertext and the key it opens to, and
seedwatch's policy: what is held is how the component composes what it is
handed, never what the census happens to say.

The merge is exercised two ways: in-process, over configurations written here,
for what it keeps and what it refuses; and as the init container runs it, in
the server's image, ahead of the server, which then answers its callers. The
cases that run an image run the one `versions/apps.yaml` pins, with podman, as the
pod runs it (`pod_containers`), but for the address in seedwatch's URL. The
callers ask from a container of the curl image `versions/apps.yaml` pins, which holds
the network the others join, gives it the callers' addresses, and holds the
server's profile. They run as `pinned_image` has it: skipped where
podman is not on `PATH`, and failed on CI's runner, which has podman; each
image pulled by its digest; and every container carrying `--rm`, a `--timeout`
and the module's label (framework/testing.md §1).

Literals written here are the upstream projects' contracts: the sections and
keys of qBittorrent's configuration at the pinned release, and those an older
release wrote (`MigrationVersion` 8, the interface's settings under
`Preferences`), the API path it answers its version at, the statuses it
answers a request with no sign-in, the `Authorization: Bearer` header it
reads an API key from and the form of a key it takes, the shape of a line of
its log, the `X-Forwarded-For` header a reverse proxy writes, the shape of
seedwatch's report, Kubernetes' Pod Security label, and the Gateway API's
spellings.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import re
import shlex
import subprocess
import tarfile
import tomllib
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import SplitResult, urlsplit

import process_sessions
import pytest
import pytest_asyncio
from apps_qbittorrent import (
    CLIENT,
    CLIENT_SECRET,
    IMAGE,
    PAGE_IMAGE,
    PEER,
    POLICY,
    SERVER,
    WATCH,
    WATCH_IMAGE,
    declare,
)
from k8s_base_installation import VERSIONS_CONFIG
from made_torrents import Made, profile_files
from mock_monitor import AUTONAME_SUFFIX, Autonaming, Recorder, declaring, run_with
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman
from pod_containers import attached, create, joining, podman
from pulumi import runtime
from rendered_pods import (
    DEPLOYMENT,
    Mount,
    SecretKey,
    config_files,
    container_of,
    environment,
    in_namespace,
    mounts,
    pod_of,
    the_one,
)
from sso_portal import ISSUER

from kluster import conventions
from kluster.components.apps import qbittorrent as qbittorrent_app
from kluster.components.apps.exposure import PORTAL
from kluster.components.apps.qbittorrent import compare_rules, qui, seedwatch, settings
from kluster.components.apps.qbittorrent.seedwatch import Policy, policy_file
from kluster.components.apps.qbittorrent.settings import FromEnvironment, OwnedSetting, Refused, merge
from kluster.conventions.routes import (
    PROXIED,
    REWRITE,
    Balancer,
    Exposure,
    Gate,
    Port,
    Route,
    SiteForward,
    Ungated,
    Vip,
)
from kluster.lib.versions import set_pins
from kluster.scripts.credentials import devices

pytestmark = pytest.mark.images(pinned('qbittorrent'), pinned('auth-canary'), pinned('seedwatch'), pinned('qui'))

HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'
SECRET = 'kubernetes:core/v1:Secret'
SERVICE = 'kubernetes:core/v1:Service'
CRONJOB = 'kubernetes:batch/v1:CronJob'
CLAIM = 'kubernetes:core/v1:PersistentVolumeClaim'
VOLUME = 'kubernetes:core/v1:PersistentVolume'
PASSWORD = 'random:index/randomPassword:RandomPassword'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'

#: Each server of the namespace, by its Deployment.
APPS = (qbittorrent_app.NAME, qui.NAME, seedwatch.NAME)

#: The API key the Secret holds once the controller opens the ciphertext, and
#: so the environment the merge runs in: one `credentials` draws, so the server
#: a case runs is a second source for the form the draw keeps to.
(API_KEY,) = devices.SEALED_DRAWS[conventions.sealed.QBITTORRENT_API_KEY.sealed_by.row].draw().values()
#: What every password the run draws comes to: the page's account's among them.
ACCOUNT_PASSWORD = 'a-password-of-the-case'
ENVIRONMENT = {seedwatch.API_KEY_VARIABLE: API_KEY}

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_qbittorrent`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: Why the cases that run an image need podman.
WHY = 'the pods are run from the pinned images with it'

#: The pin of the curl image the callers ask from.
PROBER = 'auth-canary'

#: A configuration an older release wrote, as the host's profile holds it: the
#: interface's settings under `Preferences`, which the pinned server moves to
#: `WebUI` when it starts -- another bind address, another port, names the
#: Gateways and the Service are not, no API key, and loopback answered without
#: a sign-in -- beside settings the component does not own.
KEPT = """\
[Application]
FileLogger\\Enabled=true
FileLogger\\Path=/var/lib/qBittorrent/qBittorrent/data/logs

[AutoRun]
program=/mnt/nas/Downloads/move.sh -N \\"%N\\" -F \\"%F\\"

[BitTorrent]
Session\\DefaultSavePath=/mnt/nas
Session\\Port=53363

[LegalNotice]
Accepted=true

[Meta]
MigrationVersion=8

[Preferences]
Connection\\UPnP=true
WebUI\\Address=192.0.2.7
WebUI\\AuthSubnetWhitelistEnabled=false
WebUI\\HostHeaderValidation=true
WebUI\\LocalHostAuth=false
WebUI\\Port=9876
WebUI\\ReverseProxySupportEnabled=false
WebUI\\ServerDomains=elsewhere.example
WebUI\\TrustedReverseProxiesList=
WebUI\\UseUPnP=true
"""

#: The host's profile with its interface opened to the cluster, as a call to
#: the interface's preferences can leave it: the pod ranges exempt from the
#: sign-in and trusted as reverse proxies.
OPENED = (
    KEPT.replace('WebUI\\AuthSubnetWhitelistEnabled=false', 'WebUI\\AuthSubnetWhitelistEnabled=true')
    .replace('WebUI\\ReverseProxySupportEnabled=false', 'WebUI\\ReverseProxySupportEnabled=true')
    .replace(
        'WebUI\\TrustedReverseProxiesList=\n',
        f'WebUI\\AuthSubnetWhitelist={conventions.POD_CIDR_V4}, {conventions.POD_CIDR_V6}\n'
        f'WebUI\\TrustedReverseProxiesList="{conventions.POD_CIDR_V4};{conventions.POD_CIDR_V6}"\n',
    )
)

#: How long one caller's request may take: a stop-loss. A request past it reads
#: as curl's status for it, `curl 28`, and the callers after it keep their answers.
ANSWER_TIMEOUT = 10
#: The bound on a case that runs the server: the pulls, the prober, the merge
#: and the server's start, each of which takes seconds. A stop-loss, which
#: nothing asserts on.
SERVER_CASE_TIMEOUT = 2 * PULL_TIMEOUT + 14 * COMMAND_TIMEOUT + 60
#: The same, with seedwatch's pull and its first pass beside it.
WATCH_CASE_TIMEOUT = 3 * PULL_TIMEOUT + 19 * COMMAND_TIMEOUT + 60
#: The same, with the page's pull, its set-up, the torrents laid in, and the
#: calls of a case to its API.
PAGE_CASE_TIMEOUT = WATCH_CASE_TIMEOUT + PULL_TIMEOUT + 40 * COMMAND_TIMEOUT


class Drawing(Autonaming):
    """A monitor that answers a password's `result` as the random provider would."""

    def computed(self, args: runtime.MockResourceArgs) -> dict[str, Any]:
        outputs = super().computed(args)
        return {**outputs, 'result': ACCOUNT_PASSWORD} if args.typ == PASSWORD else outputs


async def _declared(exposure: Exposure = SERVER, watch: Exposure = WATCH) -> Recorder:
    monitor = await run_with(Drawing(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = declare(exposure, watch)
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """The server, its page and seedwatch, as the `apps` program declares them."""
    return await _declared()


def deployed(monitor: Recorder, app: str) -> dict[str, Any]:
    """The pod of the Deployment `app`."""
    return pod_of(monitor, app, namespace=qbittorrent_app.NAME)


def container(monitor: Recorder, app: str) -> dict[str, Any]:
    return container_of(deployed(monitor, app))


def init(monitor: Recorder) -> dict[str, Any]:
    """The server's one init container, which merges the settings into the profile."""
    (found,) = deployed(monitor, qbittorrent_app.NAME)['spec']['initContainers']
    return found


def configuration_path(monitor: Recorder) -> str:
    """The path of the server's configuration, which the init container's command names."""
    *_, path, _ = init(monitor)['command']
    return path


def sealed_keys(monitor: Recorder) -> set[SecretKey]:
    """Each Secret key the namespace's SealedSecrets become."""
    return {
        SecretKey(it['spec']['template']['metadata']['name'], key)
        for it in in_namespace(monitor, SEALED_SECRET, qbittorrent_app.NAME)
        for key in it['spec']['encryptedData']
    }


def option(monitor: Recorder, name: str) -> str:
    """The value of the server's command-line option `--<name>=`."""
    (found,) = [
        it.split('=', 1)[1] for it in container(monitor, qbittorrent_app.NAME)['command'] if it.startswith(f'--{name}=')
    ]
    return found


def claims_of(monitor: Recorder, app: str) -> dict[str, tuple[str, Mount]]:
    """Each claim the app's container mounts, by name, with the path of its one mount and the mount."""
    held = [
        (mount.volume['persistentVolumeClaim']['claimName'], (path, mount))
        for path, mount in mounts(deployed(monitor, app), container(monitor, app)).items()
        if 'persistentVolumeClaim' in mount.volume
    ]
    assert len(dict(held)) == len(held), held
    return dict(held)


def nas_volume_of(monitor: Recorder, app: str) -> tuple[dict[str, Any], str, Mount]:
    """The app's one NAS volume, and the path and the mount its container has of it."""
    claims = claims_of(monitor, app)
    (volume,) = [it.inputs for it in monitor.of_type(VOLUME) if it.inputs['spec']['claimRef']['name'] in claims]
    return volume, *claims[volume['spec']['claimRef']['name']]


def source_of(monitor: Recorder, app: str) -> dict[str, Any]:
    """The restic source of the claim the app's container mounts."""
    claims = claims_of(monitor, app)
    (found,) = [it for it in in_namespace(monitor, SOURCE, qbittorrent_app.NAME) if it['spec']['sourcePVC'] in claims]
    return found


def owned(monitor: Recorder) -> tuple[OwnedSetting, ...]:
    """The owned settings the init container reads, at the path its command names."""
    merging = init(monitor)
    *_, path = merging['command']
    return settings.read_owned(
        config_files(monitor, deployed(monitor, qbittorrent_app.NAME), merging, namespace=qbittorrent_app.NAME)[path]
    )


def dialed(monitor: Recorder) -> SplitResult:
    """The URL seedwatch reaches the server at."""
    url: str = environment(container(monitor, seedwatch.NAME))['QB_URL']
    return urlsplit(url)


def policy_read(monitor: Recorder) -> dict[str, Any]:
    """The policy seedwatch reads, at the path its environment names."""
    serving = container(monitor, seedwatch.NAME)
    path = environment(serving)['SEEDWATCH_CONFIG']
    return tomllib.loads(
        config_files(monitor, deployed(monitor, seedwatch.NAME), serving, namespace=qbittorrent_app.NAME)[path]
    )


def written(setting: OwnedSetting) -> str:
    """The value the merge writes for `setting` in `ENVIRONMENT`."""
    if isinstance(setting.value, FromEnvironment):
        return ENVIRONMENT[setting.value.variable]
    return setting.value


def parsed(configuration: str) -> dict[str, dict[str, str]]:
    """Each section's settings, by INI key, as the server reads the file it wrote."""
    sections: dict[str, dict[str, str]] = {}
    current: dict[str, str] = {}
    for line in configuration.splitlines():
        if line.startswith('['):
            current = sections.setdefault(line.strip('[]'), {})
        elif '=' in line:
            key, _, value = line.partition('=')
            current[key] = value
    return sections


def at(configuration: dict[str, dict[str, str]], key: str) -> str | None:
    """The value a setting of the server's name, `Section/Key`, holds in the parsed file."""
    section, _, rest = key.partition('/')
    return configuration.get(section, {}).get(rest.replace('/', '\\'))


def interface_route(monitor: Recorder, gateway: str, host: str) -> dict[str, Any]:
    (found,) = [
        it
        for it in in_namespace(monitor, HTTP_ROUTE, qbittorrent_app.NAME)
        if [ref['name'] for ref in it['spec']['parentRefs']] == [gateway]
        and it['spec']['hostnames'] == [f'{host}.{conventions.ZONE_PRIMARY}']
    ]
    return found


# -- the pods ------------------------------------------------------------------


def test_each_container_runs_the_pin_it_is_handed(declared: Recorder) -> None:
    assert init(declared)['image'] == container(declared, qbittorrent_app.NAME)['image'] == str(IMAGE)
    assert container(declared, qui.NAME)['image'] == str(PAGE_IMAGE)
    assert container(declared, seedwatch.NAME)['image'] == str(WATCH_IMAGE)


@pytest.mark.parametrize('app', APPS)
def test_each_probe_asks_a_port_the_container_listens_on(declared: Recorder, app: str) -> None:
    serving = container(declared, app)
    ports = {it['name'] for it in serving['ports']}

    for probe in ('startupProbe', 'readinessProbe', 'livenessProbe'):
        if probe in serving:
            assert serving[probe]['httpGet']['port'] in ports, probe


@pytest.mark.parametrize('app', APPS)
def test_each_never_runs_beside_itself(declared: Recorder, app: str) -> None:
    """The profile is one process's, and two reconcilers, or two pages with the same rules, would reap the same torrents."""
    assert the_one(declared, DEPLOYMENT, app, namespace=qbittorrent_app.NAME)['spec']['strategy']['type'] == 'Recreate'


# -- the exposures -------------------------------------------------------------


@pytest.mark.parametrize('gateway', [conventions.GATEWAY_INTERNET, conventions.GATEWAY_LAN])
def test_the_name_is_the_pages_but_for_the_servers_api(declared: Recorder, gateway: str) -> None:
    """Each Gateway the row sets forwards the path the API is under to the server, and every other to its page."""
    answers: dict[str | None, str] = {}
    for rule in interface_route(declared, gateway, CLIENT.host)['spec']['rules']:
        (path,) = [it['path']['value'] for it in rule.get('matches', [])] or [None]
        (backend,) = rule['backendRefs']
        service = the_one(declared, SERVICE, backend['name'], namespace=qbittorrent_app.NAME)
        (port,) = service['spec']['ports']
        (app,) = [
            it
            for it in APPS
            if service['spec']['selector'].items() <= deployed(declared, it)['metadata']['labels'].items()
        ]
        listened = {it['name']: it['containerPort'] for it in container(declared, app)['ports']}
        assert listened[port['targetPort']] == port['port'] == backend['port']
        answers[path] = app

    assert answers == {None: qui.NAME, '/api/v2': qbittorrent_app.NAME}


def test_the_server_takes_peers_on_the_exposures_port(declared: Recorder) -> None:
    """The peer port's Service forwards to the server's pods, and the server listens there on both transports."""
    (peer,) = [
        it
        for it in in_namespace(declared, SERVICE, qbittorrent_app.NAME)
        if it['metadata']['name'].startswith(PEER.name)
    ]
    labels = deployed(declared, qbittorrent_app.NAME)['metadata']['labels']
    listened = {
        (it['containerPort'], it['protocol'])
        for it in container(declared, qbittorrent_app.NAME)['ports']
        if it['containerPort'] != int(option(declared, 'webui-port'))
    }

    assert int(option(declared, 'torrenting-port')) == PEER.port
    assert peer['spec']['selector'].items() <= labels.items()
    assert listened == {(PEER.port, 'TCP'), (PEER.port, 'UDP')}


def test_seedwatchs_interface_is_reached_at_home_behind_the_portals_session(declared: Recorder) -> None:
    service = the_one(declared, SERVICE, seedwatch.NAME, namespace=qbittorrent_app.NAME)
    (port,) = service['spec']['ports']
    (rule,) = interface_route(declared, conventions.GATEWAY_LAN, 'qb-watch')['spec']['rules']
    labels = deployed(declared, seedwatch.NAME)['metadata']['labels']

    assert rule['backendRefs'] == [{'name': service['metadata']['name'], 'port': port['port']}]
    assert [it['externalAuth']['http']['path'] for it in rule.get('filters', []) if it['type'] == 'ExternalAuth'] == [
        PORTAL.paths[Gate.SESSION]
    ]
    assert service['spec']['selector'].items() <= labels.items()
    assert int(environment(container(declared, seedwatch.NAME))['PORT']) == port['port']


# -- the page's way to the server and to the portal -----------------------------


def test_the_page_signs_in_as_the_client_the_portal_registers(declared: Recorder) -> None:
    """It is sent back to an address the portal registers for the client, and proves itself by what it was handed."""
    given = environment(container(declared, qui.NAME))
    secret = given['QUI__OIDC_CLIENT_SECRET']
    (held,) = [
        it.inputs['stringData']['value']
        for it in declared.of_type(SECRET)
        if f'{it.name}-{AUTONAME_SUFFIX}' == secret.name
    ]

    assert given['QUI__OIDC_ISSUER'] == ISSUER.url
    assert given['QUI__OIDC_CLIENT_ID'] == CLIENT.name
    assert given['QUI__OIDC_REDIRECT_URL'] in conventions.sso.redirect_uris(CLIENT)
    assert held[secret.key] == CLIENT_SECRET


# -- seedwatch's way to the server ---------------------------------------------


def test_seedwatch_calls_the_servers_service_on_the_port_the_server_answers_at(declared: Recorder) -> None:
    """The server refuses a request whose `Host` names a port other than its own, so the Service forwards on it unchanged."""
    url = dialed(declared)
    service = the_one(declared, SERVICE, qbittorrent_app.NAME, namespace=qbittorrent_app.NAME)
    (port,) = service['spec']['ports']

    assert url.hostname == service['metadata']['name']
    assert url.port == port['port'] == int(option(declared, 'webui-port'))


def test_seedwatch_starts_after_the_server_it_calls(declared: Recorder) -> None:
    """A pass that meets no server is not made again for an hour, so one lost at the start is an hour of no report."""
    (wait,) = deployed(declared, seedwatch.NAME)['spec']['initContainers']
    url = dialed(declared)

    assert wait['command'][-2:] == [url.hostname, str(url.port)]


@pytest.mark.parametrize('app', APPS)
def test_each_pod_that_reads_the_api_key_rolls_when_it_changes(declared: Recorder, app: str) -> None:
    """Each reads the key at its start alone, so a rotation revokes the old key only once every one of them has rolled."""
    spec = deployed(declared, app)['spec']
    reads = {
        given for each in [*spec.get('initContainers', []), *spec['containers']] for given in environment(each).values()
    }

    assert reads & sealed_keys(declared)
    assert (
        the_one(declared, DEPLOYMENT, app, namespace=qbittorrent_app.NAME)['metadata']['annotations'][
            'reloader.stakater.com/auto'
        ]
        == 'true'
    )


def test_the_merge_and_seedwatch_read_the_api_key_from_the_secret_its_sealed_value_becomes(declared: Recorder) -> None:
    """The key the merge writes into the profile is the one seedwatch sends, because both read the one Secret's key."""
    (api_key,) = [it.value for it in owned(declared) if isinstance(it.value, FromEnvironment)]
    merging = environment(init(declared))
    sending = environment(container(declared, seedwatch.NAME))

    assert merging[api_key.variable] == sending[seedwatch.API_KEY_VARIABLE]
    assert merging[api_key.variable] in sealed_keys(declared)


def test_the_server_answers_at_seedwatchs_name_and_at_each_of_the_routes(declared: Recorder) -> None:
    """The names the server answers at are each that a request carries: the route's, and the one seedwatch dials."""
    (domains,) = [written(it) for it in owned(declared) if it.key == 'WebUI/ServerDomains']
    answered = domains.strip('"').split(';')

    assert dialed(declared).hostname in answered
    assert f'{CLIENT.host}.{conventions.ZONE_PRIMARY}' in answered


@pytest.mark.parametrize('app', [qui.NAME, seedwatch.NAME])
def test_what_reads_the_seeding_tree_reads_it_at_the_path_the_server_reports_it_under(
    declared: Recorder, app: str
) -> None:
    """Each reads a file at the server's path for it, so its mount of the tree is where the server's export puts it."""
    server_volume, server_path, _ = nas_volume_of(declared, qbittorrent_app.NAME)
    volume, path, mount = nas_volume_of(declared, app)
    under = PurePosixPath(volume['spec']['nfs']['path']).relative_to(server_volume['spec']['nfs']['path'])

    assert path == str(PurePosixPath(server_path) / under)
    assert mount.read_only is True
    assert volume['spec']['nfs']['readOnly'] is True


def test_seedwatchs_policy_names_the_seeding_tree_where_it_is_mounted(declared: Recorder) -> None:
    _, path, _ = nas_volume_of(declared, seedwatch.NAME)

    assert policy_read(declared)['scan']['downloads'] == path


def test_seedwatch_reads_its_policy_where_the_environment_says(declared: Recorder) -> None:
    serving = container(declared, seedwatch.NAME)
    held = mounts(deployed(declared, seedwatch.NAME), serving)

    assert held[environment(serving)['SEEDWATCH_CONFIG']].read_only is True


# -- the claims ------------------------------------------------------------------


def test_the_namespace_is_one_whose_writer_key_is_sealed() -> None:
    assert conventions.BackupFamily.VOLSYNC in conventions.BACKED_NAMESPACES[qbittorrent_app.NAME]


def test_the_profile_is_the_backed_up_claim_the_server_runs_on(declared: Recorder) -> None:
    """The server keeps its profile where its command line says, and a mover reads it as the user that wrote it."""
    pod = deployed(declared, qbittorrent_app.NAME)
    source = source_of(declared, qbittorrent_app.NAME)
    path, _ = claims_of(declared, qbittorrent_app.NAME)[source['spec']['sourcePVC']]

    assert path == option(declared, 'profile')
    assert configuration_path(declared).startswith(f'{path}/')
    assert source['spec']['restic']['moverSecurityContext']['runAsUser'] == pod['spec']['securityContext']['runAsUser']


def test_seedwatchs_logs_are_the_backed_up_claim_at_its_data_directory(declared: Recorder) -> None:
    pod = deployed(declared, seedwatch.NAME)
    source = source_of(declared, seedwatch.NAME)
    path, _ = claims_of(declared, seedwatch.NAME)[source['spec']['sourcePVC']]

    assert path == environment(container(declared, seedwatch.NAME))['DATA_DIR']
    assert source['spec']['restic']['moverSecurityContext']['runAsUser'] == pod['spec']['securityContext']['runAsUser']


def test_the_server_mounts_the_whole_export_writable_at_the_path_the_host_saw_it_at(declared: Recorder) -> None:
    """The profile names every payload by the host's path, and a hard link into `Media` takes one mount of the export."""
    volume, path, mount = nas_volume_of(declared, qbittorrent_app.NAME)

    assert volume['spec']['nfs']['path'] == conventions.NAS_EXPORT
    assert path == volume['spec']['nfs']['path']
    assert volume['spec']['nfs']['readOnly'] is False
    assert not mount.read_only


# -- the policy file -------------------------------------------------------------


def test_the_policy_file_reads_back_as_the_policy() -> None:
    """Each setting seedwatch reads from the file is the policy's, the tree the server's."""
    read = tomllib.loads(policy_file(POLICY, downloads='/srv/tree'))

    assert read['scan'] == {
        'downloads': '/srv/tree',
        'managed_categories': list(POLICY.managed_categories),
        'grace_hours': POLICY.grace_hours,
        'interval_minutes': POLICY.interval_minutes,
    }
    assert read['reap'] == {
        'dry_run': POLICY.dry_run,
        'default_ratio': POLICY.default_ratio,
        'trackers': {
            host: {'ratio': it.ratio} | ({} if it.or_seed_days is None else {'or_seed_days': it.or_seed_days})
            for host, it in POLICY.trackers.items()
        },
    }


def test_a_policy_with_a_number_the_file_cannot_hold_is_refused() -> None:
    with pytest.raises(ValueError, match='finite'):
        _ = Policy(managed_categories=(), grace_hours=float('inf'), interval_minutes=60, dry_run=True, default_ratio=4)


# -- the merge, in-process ------------------------------------------------------


@pytest.fixture(scope='module', name='kept_merged')
def kept_merged_fixture(declared: Recorder) -> dict[str, dict[str, str]]:
    return parsed(merge(KEPT, owned(declared), ENVIRONMENT))


def test_the_merge_sets_each_owned_setting_where_the_pinned_server_reads_it(
    declared: Recorder, kept_merged: dict[str, dict[str, str]]
) -> None:
    for setting in owned(declared):
        assert at(kept_merged, setting.key) == written(setting), setting.key


def test_the_merge_removes_each_key_the_servers_migration_would_move_over_an_owned_one(
    declared: Recorder, kept_merged: dict[str, dict[str, str]]
) -> None:
    """The server moves an older release's key over the newer one when it starts, so one left behind would undo the merge."""
    kept = parsed(KEPT)
    replaced = [key for setting in owned(declared) for key in setting.replaces]

    assert [key for key in replaced if at(kept, key) is not None] != []
    assert [key for key in replaced if at(kept_merged, key) is not None] == []


def test_the_merge_keeps_every_other_line_where_the_profile_had_it(declared: Recorder) -> None:
    """A setting the component does not own, the command run on completion among them, stays as the file holds it, in its order."""
    settings_owned = owned(declared)
    touched = {key for it in settings_owned for key in (it.key, *it.replaces)}

    def untouched(text: str) -> list[str]:
        section = ''
        lines: list[str] = []
        for line in text.splitlines():
            if line.startswith('['):
                section = line.strip('[]')
            elif '=' in line and f'{section}/{line.partition("=")[0].replace(chr(92), "/")}' not in touched:
                lines.append(f'{section}: {line}')
        return lines

    assert untouched(merge(KEPT, settings_owned, ENVIRONMENT)) == untouched(KEPT)
    assert 'AutoRun: program=/mnt/nas/Downloads/move.sh -N \\"%N\\" -F \\"%F\\"' in untouched(KEPT)


def test_a_server_with_no_configuration_takes_the_owned_settings_as_its_initial_state(declared: Recorder) -> None:
    result = parsed(merge(None, owned(declared), ENVIRONMENT))

    assert {(it.key, at(result, it.key)) for it in owned(declared)} == {(it.key, written(it)) for it in owned(declared)}
    assert sum(len(it) for it in result.values()) == len(owned(declared))


def test_merging_twice_changes_nothing_the_first_merge_wrote(declared: Recorder) -> None:
    once = merge(KEPT, owned(declared), ENVIRONMENT)

    assert merge(once, owned(declared), ENVIRONMENT) == once


@pytest.mark.parametrize(
    'configuration',
    [
        pytest.param('', id='empty'),
        pytest.param(KEPT[: KEPT.index('WebUI\\Port=') + len('WebUI\\Po')], id='cut-within-a-line'),
        pytest.param(KEPT.replace('[Meta]\n', '[Meta]\nnot a setting\n'), id='a-line-of-no-shape'),
    ],
)
def test_the_merge_refuses_a_configuration_not_in_the_shape_the_server_writes(
    declared: Recorder, configuration: str
) -> None:
    """The server would read such a file as fewer settings than it kept, and a merge over it would write that back whole."""
    with pytest.raises(Refused):
        _ = merge(configuration, owned(declared), ENVIRONMENT)


def test_the_merge_writes_the_api_key_credentials_draws(declared: Recorder) -> None:
    """The key `credentials derived qbittorrent-api-key generate` seals is one the merge takes, and each draw is fresh."""
    draw = devices.SEALED_DRAWS[conventions.sealed.QBITTORRENT_API_KEY.sealed_by.row]
    (data_key,) = draw.sealed.keys
    first, second = draw.draw()[data_key], draw.draw()[data_key]

    merged = parsed(merge(KEPT, owned(declared), {seedwatch.API_KEY_VARIABLE: first}))

    assert at(merged, 'WebUI/APIKey') == first
    assert first != second


@pytest.mark.parametrize(
    'environment',
    [
        pytest.param({}, id='absent'),
        pytest.param({seedwatch.API_KEY_VARIABLE: ''}, id='empty'),
        pytest.param({seedwatch.API_KEY_VARIABLE: API_KEY[:-1]}, id='short'),
        pytest.param({seedwatch.API_KEY_VARIABLE: f'qbx_{API_KEY[4:]}'}, id='another-prefix'),
        pytest.param({seedwatch.API_KEY_VARIABLE: f'{API_KEY[:-1]};'}, id='outside-the-alphabet'),
    ],
)
def test_the_merge_refuses_an_api_key_the_server_would_drop(declared: Recorder, environment: dict[str, str]) -> None:
    """The server drops a key not in its form without a word, and every request bearing it is then refused."""
    with pytest.raises(Refused, match=seedwatch.API_KEY_VARIABLE) as refused:
        _ = merge(KEPT, owned(declared), environment)

    assert not any(value and value in str(refused.value) for value in environment.values())


# -- the server, as the pod runs it ------------------------------------------------


def start_prober(prober: str, profile: str, addresses: Sequence[str]) -> None:
    """The container the callers ask from, with the network and the profile the others are given.

    The network has each of `addresses`. The profile is an empty volume at
    `profile`, which every user writes to.
    """
    _ = podman(
        'run', '--detach', '--rm', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}',
        process_sessions.LOG_TO_FILE, f'--name={prober}', '--network=none', '--user=0:0', '--cap-drop=all',
        '--cap-add=NET_ADMIN', f'--volume={profile}',
        '--entrypoint=sleep', pulled(pinned(PROBER)), str(CONTAINER_TIMEOUT),
    )  # fmt: skip
    _ = podman(
        'exec', prober, 'sh', '-c',
        'chmod 1777 "$1" && shift && for address; do ip address add "$address/32" dev lo || exit; done',
        'sh', profile, *addresses,
    )  # fmt: skip


def create_server(
    monitor: Recorder, name: str, prober: str, scratch: Path, configuration: str, *, export: Path | None = None
) -> None:
    """The server's pod in the prober's network, over a profile that holds `configuration`: its init container run to its end, and the server's created.

    The pod's empty directory is one under `scratch`, which both containers mount.
    `export` stands where the server mounts the NAS's.
    """
    reference = pulled(pinned('qbittorrent'))
    pod, merging, serving = (
        deployed(monitor, qbittorrent_app.NAME),
        init(monitor),
        container(monitor, qbittorrent_app.NAME),
    )
    context = pod['spec']['securityContext']
    (at,) = [path for path, mount in mounts(pod, serving).items() if 'emptyDir' in mount.volume]
    empty = scratch / 'empty'
    empty.mkdir()
    # The pod's user is none of the case's, and writes the directory as anyone.
    empty.chmod(0o777)
    _ = process_sessions.run(
        [
            'podman', 'exec', '--interactive', f'--user={int(context["runAsUser"])}:{int(context["runAsGroup"])}', prober,
            'sh', '-c', 'mkdir -p "${1%/*}" && cat >"$1"', 'sh', configuration_path(monitor),
        ],
        input=configuration.encode(),
        timeout=COMMAND_TIMEOUT,
        check=True,
    )  # fmt: skip
    merge_name = f'{name}-settings'
    with process_sessions.removing(merge_name, timeout=COMMAND_TIMEOUT):
        create(
            reference,
            pod,
            merging,
            name=merge_name,
            label=LABEL,
            files=config_files(monitor, pod, merging, namespace=qbittorrent_app.NAME),
            volumes={at: empty},
            volumes_from=prober,
            secrets=dict.fromkeys(sealed_keys(monitor), API_KEY),
        )
        _ = podman('start', '--attach', merge_name)
    create(
        reference,
        pod,
        serving,
        name=name,
        label=LABEL,
        network=joining(prober),
        volumes={at: empty} | ({nas_volume_of(monitor, qbittorrent_app.NAME)[1]: export} if export else {}),
        volumes_from=prober,
    )


@dataclass(frozen=True)
class Caller:
    """A request to the server: the address it is asked from, its URL and its headers."""

    source: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict[str, str])


def asked(prober: str, callers: Mapping[str, Caller]) -> dict[str, str]:
    """The status the server answers the prober's curl for each of `callers`, by name, once it takes a connection at the first of their URLs.

    One `podman exec` asks for them all, each with a curl of its own, and
    prints a line for each caller: its name and its status. Where no answer
    came whole, curl's own status stands in its place, as `curl 28` for one
    past `ANSWER_TIMEOUT`. No other part of an answer is printed, so none can
    stand for another caller's line.
    """
    curl = ['curl', '-s', '-o', '/dev/null', '-m', str(ANSWER_TIMEOUT)]
    curls = {
        name: [*curl, '--interface', caller.source]
        + [word for key, value in caller.headers.items() for word in ('-H', f'{key}: {value}')]
        + ['-w', f'{name} %{{exitcode}} %{{http_code}}\\n', caller.url]
        for name, caller in callers.items()
    }
    first, *_ = callers.values()
    # curl's status 7 is a connection refused.
    wait = f'while {shlex.join([*curl, first.url])}; [ $? -eq 7 ]; do sleep 0.2; done'
    steps = [wait, *map(shlex.join, curls.values()), 'true']
    said = process_sessions.run(
        ['podman', 'exec', prober, 'sh', '-c', '\n'.join(steps)],
        timeout=COMMAND_TIMEOUT + 30 + len(callers) * ANSWER_TIMEOUT,
        check=True,
    ).stdout.decode()
    lines = (line.split() for line in said.splitlines())
    return {name: status if ended == '0' else f'curl {ended}' for name, ended, status in lines}


@dataclass(frozen=True)
class Served:
    """The server run as its pod runs it, over a profile that held `OPENED`, and what is asked of it from beside it."""

    prober: str
    #: The addresses the prober's network holds: the server's pod's, and its callers'.
    pod: str
    cilium_host: str
    envoy: str
    watcher: str
    other_pod: str


@pytest.fixture(scope='module')
def served(declared: Recorder, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Served]:
    require_podman(WHY)
    pod, cilium_host, envoy, watcher, other_pod = (str(conventions.POD_CIDR_V4[n]) for n in (10, 1, 20, 30, 40))
    run = uuid.uuid4().hex[:12]
    name, prober = f'kluster-test-qbittorrent-{run}', f'kluster-test-qbittorrent-prober-{run}'
    with process_sessions.removing(name, prober, timeout=COMMAND_TIMEOUT):
        start_prober(prober, option(declared, 'profile'), [pod, cilium_host, envoy, watcher])
        create_server(declared, name, prober, tmp_path_factory.mktemp('served'), OPENED)
        _ = podman('start', name)
        yield Served(prober, pod, cilium_host, envoy, watcher, other_pod)


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_the_server_answers_a_request_with_the_api_key_and_asks_every_other_to_sign_in(
    declared: Recorder, served: Served
) -> None:
    """Run as the pod runs it after the merge over a profile opened to the cluster, the server admits the key alone.

    Each caller asks from an address of its own in the network the server's
    container shares. seedwatch calls from an address in the pod ranges at
    the `Host` its URL names, with the key and without it. Envoy connects from
    the pod ranges and appends its peer to `X-Forwarded-For`: a pod of the
    cluster, so that every address in the header is in the pod ranges, and a
    caller that wrote `127.0.0.1` there ahead of its own. A caller on the pod's
    own loopback asks too, which `OPENED` exempts from the sign-in. Only the
    request with the key is answered. The kubelet probes from the address `cilium_host`
    holds, and the interface answers its probe. `OPENED` exempts the pod ranges
    from the sign-in and trusts them as reverse proxies, under the keys an older
    release used, which the server moves to the current ones as it starts, and
    it holds no key and exempts loopback; it also names another port, a bind
    address the pod does not have, and names the requests do not carry, so a
    server that read it unmerged would answer none.
    """
    probe = container(declared, qbittorrent_app.NAME)['readinessProbe']['httpGet']
    port = int(option(declared, 'webui-port'))
    envoy, watcher, other_pod = served.envoy, served.watcher, served.other_pod
    seedwatch_host = dialed(declared).netloc
    interface = f'{CLIENT.host}.{conventions.ZONE_PRIMARY}'
    keyed = {'Authorization': f'Bearer {API_KEY}'}
    version = f'http://{served.pod}:{port}/api/v2/app/version'
    callers = {
        'kubelet': Caller(served.cilium_host, f'http://{served.pod}:{port}{probe["path"]}'),
        'keyed': Caller(watcher, version, {'Host': seedwatch_host, **keyed}),
        'unkeyed': Caller(watcher, version, {'Host': seedwatch_host}),
        'a-pod': Caller(envoy, version, {'Host': interface, 'X-Forwarded-For': other_pod}),
        'forged-loopback': Caller(envoy, version, {'Host': interface, 'X-Forwarded-For': f'127.0.0.1, {other_pod}'}),
        'on-loopback': Caller('127.0.0.1', f'http://127.0.0.1:{port}/api/v2/app/version'),
    }

    assert asked(served.prober, callers) == {
        'kubelet': '200',
        'keyed': '200',
        'unkeyed': '403',
        'a-pod': '403',
        'forged-loopback': '403',
        'on-loopback': '403',
    }


@pytest.mark.timeout(SERVER_CASE_TIMEOUT)
def test_the_servers_log_is_its_containers_output(declared: Recorder, tmp_path: Path) -> None:
    """Run as the pod runs it over a profile that keeps its log in a file, the server logs to its container's output.

    It writes its lines out when it ends, which it is asked to once it answers.
    """
    require_podman(WHY)
    pod_address = str(conventions.POD_CIDR_V4[10])
    run = uuid.uuid4().hex[:12]
    name, prober = f'kluster-test-qbittorrent-{run}', f'kluster-test-qbittorrent-prober-{run}'

    with process_sessions.removing(name, prober, timeout=COMMAND_TIMEOUT):
        start_prober(prober, option(declared, 'profile'), [pod_address])
        create_server(declared, name, prober, tmp_path, KEPT)
        with attached(name, tmp_path) as server:
            _ = asked(
                prober, {'answering': Caller(pod_address, f'http://{pod_address}:{option(declared, "webui-port")}')}
            )
            _ = podman('kill', '--signal=TERM', name)
            _ = server.command.wait(timeout=COMMAND_TIMEOUT)
            said = server.output.read_text()

    assert re.search(r'^\(N\) [-:T0-9]+ - qBittorrent \S+ started\.', said, re.MULTILINE), said


def reported(monitor: Recorder, prober: str, address: str, tree: Path | None = None) -> tuple[dict[str, Any], str]:
    """What seedwatch, run as its pod runs it in the prober's network, answers once a pass has ended, and its log; its URL names the server at `address`, and `tree` stands where it mounts the seeding tree."""
    pod, serving = deployed(monitor, seedwatch.NAME), container(monitor, seedwatch.NAME)
    env = environment(serving)
    url_declared = dialed(monitor)
    url = url_declared._replace(netloc=f'{address}:{url_declared.port}').geturl()
    watch = f'kluster-test-qbittorrent-seedwatch-{uuid.uuid4().hex[:12]}'

    with process_sessions.removing(watch, timeout=COMMAND_TIMEOUT):
        _ = asked(prober, {'answering': Caller(address, url)})
        create(
            pulled(pinned('seedwatch')),
            pod,
            {**serving, 'env': [it | {'value': url} if it['name'] == 'QB_URL' else it for it in serving['env']]},
            name=watch,
            label=LABEL,
            volumes={nas_volume_of(monitor, seedwatch.NAME)[1]: tree} if tree else {},
            network=joining(prober),
            files=config_files(monitor, pod, serving, namespace=qbittorrent_app.NAME),
            secrets=dict.fromkeys(sealed_keys(monitor), API_KEY),
        )
        _ = podman('start', watch)
        report = f'http://127.0.0.1:{env["PORT"]}{serving["readinessProbe"]["httpGet"]["path"]}'
        answered = process_sessions.run(
            [
                'podman',
                'exec',
                prober,
                'sh',
                '-c',
                f'until body=$(curl -sf {report}) && echo "$body" | grep -q \'"report":{{\\|"error":{{\'; '
                f'do sleep 0.1; done; echo "$body"',
            ],
            timeout=COMMAND_TIMEOUT + 60,
            check=True,
        )
        shown = process_sessions.run(['podman', 'logs', watch], timeout=COMMAND_TIMEOUT)
        logs = (shown.stdout + shown.stderr).decode()

    return json.loads(answered.stdout), logs


@pytest.mark.timeout(WATCH_CASE_TIMEOUT)
def test_seedwatch_run_as_its_pod_runs_it_reconciles_against_the_server(declared: Recorder, served: Served) -> None:
    """seedwatch, run as its pod runs it beside the server, reads its policy and finishes a pass through the server's API.

    It holds the key the Secret does, and its URL names the server's address in
    place of its Service, since no name resolves in the containers' network: a
    pass that finishes is one whose every call the server answered. Its report
    carries the policy's `dry_run`, so it read the rendered file. It starts
    once the server answers, since a pass that fails waits out the policy's
    interval before the next.
    """
    body, logs = reported(declared, served.prober, served.pod)
    assert body['error'] is None, logs
    assert body['report'] is not None
    assert body['dry_run'] is POLICY.dry_run


# -- the page, as its pod runs it, beside the server and seedwatch ------------------

#: The torrents the server holds beside the page and seedwatch, which the
#: policy of the case, `POLICY`, says something of each of.
TORRENTS = (
    Made(name='dropped.mkv', category='films'),
    Made(name='linked.mkv', category='films', linked=True),
    Made(name='fresh.mkv', category='films', finished_days=0.5),
    Made(name='unmanaged.mkv', category='books'),
    Made(name='kept.mkv', category='films', tags=('Keep',), ratio=9),
    Made(name='unfinished.mkv', category='films', tags=('ToDelete',), ratio=9, complete=False),
    Made(name='marked-and-kept.mkv', category='films', tags=('ToDelete', 'Keep'), ratio=9),
    Made(name='marked.mkv', category='films', tags=('ToDelete',), ratio=3.9),
    Made(name='marked-seeded.mkv', category='films', tags=('ToDelete',), ratio=4.1),
    Made(name='marked-linked.mkv', category='films', tags=('ToDelete',), ratio=4.1, linked=True),
    Made(name='marked-by-hand.mkv', category='books', tags=('ToDelete',), ratio=4.1),
    # A tracker whose ratio is under the policy's default and one whose ratio is
    # over it, each at the host that its key is and at one under that.
    Made(name='low-itself.mkv', category='films', tags=('ToDelete',), ratio=1.1, tracker='tracker.example'),
    Made(name='low-under.mkv', category='films', tags=('ToDelete',), ratio=1.1, tracker='announce.tracker.example'),
    Made(name='low-early.mkv', category='films', tags=('ToDelete',), ratio=0.9, tracker='announce.tracker.example'),
    Made(name='high-itself.mkv', category='films', tags=('ToDelete',), ratio=4.1, tracker='slow.example'),
    Made(name='high-under.mkv', category='films', tags=('ToDelete',), ratio=4.1, tracker='announce.slow.example'),
    Made(name='high-long.mkv', category='films', tags=('ToDelete',), finished_days=31, tracker='slow.example'),
    Made(name='two-keys.mkv', category='films', tags=('ToDelete',), ratio=4.1, tracker='own.tracker.example'),
    Made(
        name='unfinished-long.mkv',
        category='films',
        tags=('ToDelete',),
        finished_days=31,
        tracker='slow.example',
        complete=False,
    ),
    Made(name='shared.mkv', category='films', tags=('ToDelete',), ratio=4.1, note='one'),
    Made(name='shared.mkv', category='films', tags=('Keep',), note='another'),
)


@dataclass(frozen=True)
class Page:
    """qui run as its pod runs it, in the network of `prober`, beside a server that holds `TORRENTS`."""

    prober: str
    #: The server's address there.
    server: str
    #: The options of a container in that network that finds the server and qui by the names of their Services.
    network: Sequence[str]
    #: The seeding tree, which the server and qui mount.
    tree: Path

    def ask(self, path: str, body: object = None, *, method: str | None = None) -> str:
        """The body qui answers, and its status on a line of its own; waits while nothing listens."""
        data = ['--request', method] if method else []
        data += [] if body is None else ['--data', json.dumps(body)]
        return podman(
            'exec', self.prober, 'curl', '-sS', '-m', str(ANSWER_TIMEOUT), '--retry', '20', '--retry-delay', '1',
            '--retry-connrefused', '--cookie', '/tmp/jar', '--cookie-jar', '/tmp/jar', '-H', 'Content-Type: application/json', '-H', 'X-Requested-With: a-case',
            *data, '-w', '\\n%{http_code}', f'http://127.0.0.1:{qui.PORT}{path}',
        )  # fmt: skip

    def read(self, path: str, body: object = None, *, method: str | None = None) -> Any:
        answer, _, status = self.ask(path, body, method=method).rpartition('\n')
        assert status.startswith('2'), (path, status, answer)
        return json.loads(answer)

    def sign_in(self) -> None:
        _ = self.read('/api/auth/login', {'username': qui.ACCOUNT, 'password': ACCOUNT_PASSWORD})

    def connected(self) -> dict[str, Any]:
        """The one server qui has, once qui has reached it."""
        while True:
            (found,) = self.read('/api/instances')
            if found['connected']:
                return found

    def torrents(self, server: str) -> list[tuple[str, str]]:
        """Each torrent of the server at the path `server`, by its hash, with its tags."""
        held = self.read(f'{server}/torrents?limit={10 * len(TORRENTS)}')['torrents']
        return sorted((it['hash'], it['tags']) for it in held)


def secrets(monitor: Recorder) -> dict[SecretKey, str]:
    """What each Secret key the pods read holds."""
    drawn = {
        SecretKey(f'{it.name}-{AUTONAME_SUFFIX}', key): value
        for it in monitor.of_type(SECRET)
        for key, value in it.inputs['stringData']['value'].items()
    }
    return dict.fromkeys(sealed_keys(monitor), API_KEY) | drawn


@pytest.fixture(scope='module')
def page(declared: Recorder, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Page]:
    require_podman(WHY)
    scratch = tmp_path_factory.mktemp('page')
    _, export, _ = nas_volume_of(declared, qbittorrent_app.NAME)
    _, tree, _ = nas_volume_of(declared, qui.NAME)
    laid = scratch / 'export'
    downloads, library = laid / PurePosixPath(tree).relative_to(export), laid / 'Media'
    downloads.mkdir(parents=True)
    library.mkdir()
    profile = profile_files(TORRENTS, tree=downloads, library=library, folder=tree)
    pod, serving = deployed(declared, qui.NAME), container(declared, qui.NAME)
    (setting_up,) = pod['spec']['initContainers']
    (state,) = [path for path in mounts(pod, serving) if path in mounts(pod, setting_up)]
    address = str(conventions.POD_CIDR_V4[10])
    run = uuid.uuid4().hex[:12]
    server, prober, holder, name = (f'kluster-test-page-{it}-{run}' for it in ('server', 'prober', 'state', 'qui'))
    with process_sessions.removing(server, name, f'{name}-set-up', prober, holder, timeout=COMMAND_TIMEOUT):
        start_prober(prober, option(declared, 'profile'), [address])
        lay_profile(declared, prober, profile)
        create_server(declared, server, prober, scratch, KEPT, export=laid)
        _ = podman('start', server)
        # Its volume is the pod's empty directory.
        start_prober(holder, state, [])
        network = [*joining(prober), *(f'--add-host={it}:{address}' for it in (dialed(declared).hostname, qui.NAME))]
        # Twice, as the pod's start after its node's restart finds the state
        # of the one before it.
        for _ in range(2):
            create(
                pulled(pinned('qui')), pod, setting_up, name=f'{name}-set-up', label=LABEL, network=network,
                files=config_files(declared, pod, setting_up, namespace=qbittorrent_app.NAME),
                volumes_from=holder, secrets=secrets(declared),
            )  # fmt: skip
            _ = podman('start', '--attach', f'{name}-set-up', timeout=COMMAND_TIMEOUT + 60)
        create(
            pulled(pinned('qui')), pod, serving, name=name, label=LABEL, network=network,
            volumes={tree: downloads}, volumes_from=holder, secrets=secrets(declared),
        )  # fmt: skip
        _ = podman('start', name)
        yield Page(prober, address, network, downloads)


def seedwatch_report(monitor: Recorder, page: Page) -> dict[str, Any]:
    """What seedwatch says of the page's server after one pass."""
    body, logs = reported(monitor, page.prober, page.server, page.tree)
    assert body['error'] is None, logs
    report: dict[str, Any] = body['report']
    return report


def comparison(monitor: Recorder, page: Page) -> subprocess.CompletedProcess[bytes]:
    """One run of the CronJob's pod against the page."""
    pod = the_one(monitor, CRONJOB)['spec']['jobTemplate']['spec']['template']
    comparing = container_of(pod)
    name = f'kluster-test-page-comparison-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        create(
            pulled(pinned('qbittorrent')), pod, comparing, name=name, label=LABEL, network=page.network,
            files=config_files(monitor, pod, comparing, namespace=qbittorrent_app.NAME), secrets=secrets(monitor),
        )  # fmt: skip
        return process_sessions.run(['podman', 'start', '--attach', name], timeout=COMMAND_TIMEOUT + 60)


def lay_profile(monitor: Recorder, prober: str, files: Mapping[str, bytes]) -> None:
    """Lays `files` into the server's profile, which `prober` holds, as the server's own."""
    context = deployed(monitor, qbittorrent_app.NAME)['spec']['securityContext']
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as tar:
        for path, content in files.items():
            member = tarfile.TarInfo(f'qBittorrent/{path}')
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
    _ = process_sessions.run(
        [
            'podman', 'exec', '--interactive', f'--user={int(context["runAsUser"])}:{int(context["runAsGroup"])}', prober,
            'tar', '-x', '-C', option(monitor, 'profile'),
        ],
        input=stream.getvalue(),
        timeout=COMMAND_TIMEOUT,
        check=True,
    )  # fmt: skip


@pytest.mark.timeout(PAGE_CASE_TIMEOUT)
def test_the_rules_say_of_each_torrent_what_seedwatch_does_and_change_none(declared: Recorder, page: Page) -> None:
    """seedwatch, run beside qui with the policy its rules are rendered from, is what the rules are held to.

    Both only say what they would do: seedwatch which torrents it would tag,
    and which it would delete, with their files or without them, and qui the
    same by a preview of each rule as it answers it. Each rule is then run, and
    the server's torrents and their tags are what they were.
    """
    report = seedwatch_report(declared, page)
    page.sign_in()
    path = f'/api/instances/{page.connected()["id"]}'
    before = page.torrents(path)
    marked, deleted = set[str](), set[tuple[str, bool]]()
    for rule in page.read(f'{path}/automations'):
        found = page.read(f'{path}/automations/preview', {**rule, 'previewLimit': len(TORRENTS)})['examples']
        if 'delete' in rule['conditions']:
            deleted |= {(it['hash'], not it['filesKept']) for it in found}
        else:
            marked |= {it['hash'] for it in found}
        assert page.read(f'{path}/automations/{rule["id"]}/apply', {})['status'] == 'dry-run-completed'

    said = {action: [it for it in report['actions_taken'] if it['action'] == action] for action in ('autotag', 'reap')}
    assert all(said.values())
    assert marked == {it['hash'] for it in said['autotag']}
    assert deleted == {(it['hash'], it['delete_files']) for it in said['reap']}
    assert page.torrents(path) == before
    assert {tags for _, tags in before} == {', '.join(sorted(it.tags, key=str.lower)) for it in TORRENTS}


@pytest.mark.timeout(PAGE_CASE_TIMEOUT)
def test_the_comparison_passes_what_the_set_up_gave_qui_and_fails_what_somebody_changed(
    declared: Recorder, page: Page
) -> None:
    """Run as the CronJob's pod runs it: once as the pod came up, and once after a person signed in has made one rule act."""
    given = comparison(declared, page)
    page.sign_in()
    path = f'/api/instances/{page.connected()["id"]}/automations'
    (rule, *_) = page.read(path)
    _ = page.read(f'{path}/{rule["id"]}', {**rule, 'dryRun': False}, method='PUT')
    try:
        changed = comparison(declared, page)
    finally:
        _ = page.read(f'{path}/{rule["id"]}', rule, method='PUT')

    assert (given.returncode, changed.returncode) == (0, 1), (given.stderr, changed.stderr)
    assert rule['name'] in changed.stderr.decode()


@pytest.mark.timeout(PAGE_CASE_TIMEOUT)
def test_a_set_up_that_fails_ends_the_pods_start_and_names_its_step(declared: Recorder) -> None:
    """qui refuses a rule it cannot read, and the init container ends with a status that keeps the pod from serving."""
    require_podman(WHY)
    pod = deployed(declared, qui.NAME)
    (setting_up,) = pod['spec']['initContainers']
    files = config_files(declared, pod, setting_up, namespace=qbittorrent_app.NAME)
    *_, last = sorted(path for path in files if path.endswith('.json'))
    name = f'kluster-test-page-set-up-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        create(
            pulled(pinned('qui')), pod, setting_up, name=name, label=LABEL,
            files=files | {last: '{}'}, secrets=secrets(declared),
        )  # fmt: skip
        ended = process_sessions.run(['podman', 'start', '--attach', name], timeout=COMMAND_TIMEOUT + 60)

    assert ended.returncode != 0
    assert PurePosixPath(last).name in ended.stdout.decode().splitlines()[-1]


#: A server and two rules, as the comparison is given them.
SERVER_GIVEN = {'name': 'a-server', 'isActive': True}
RULES_GIVEN = ({'name': 'one', 'dryRun': True}, {'name': 'two', 'dryRun': True})


@pytest.mark.parametrize(
    'changed',
    [
        pytest.param({'servers': []}, id='the-server-gone'),
        pytest.param({'servers': [{**SERVER_GIVEN, 'isActive': False}]}, id='the-server-switched-off'),
        pytest.param({'servers': [SERVER_GIVEN, {**SERVER_GIVEN, 'name': 'another'}]}, id='a-second-server'),
        pytest.param({'running': RULES_GIVEN[:1]}, id='a-rule-gone'),
        pytest.param({'running': [RULES_GIVEN[0], {**RULES_GIVEN[1], 'dryRun': False}]}, id='a-rule-changed'),
        pytest.param({'running': [*RULES_GIVEN, {'name': 'three'}]}, id='a-rule-more'),
        pytest.param({'everywhere': [{'name': 'three'}]}, id='a-rule-for-every-server'),
    ],
)
def test_whatever_else_runs_than_what_was_given_is_a_difference(changed: Mapping[str, Any]) -> None:
    """What qui adds to its answers by itself is none."""
    answered: dict[str, Sequence[Mapping[str, Any]]] = {
        'servers': [{**SERVER_GIVEN, 'connected': False}],
        'running': [{**rule, 'id': n, 'createdAt': 'then'} for n, rule in enumerate(RULES_GIVEN)],
        'everywhere': [],
    }

    assert compare_rules.differences(SERVER_GIVEN, RULES_GIVEN, **answered) == []
    assert compare_rules.differences(SERVER_GIVEN, RULES_GIVEN, **{**answered, **changed}) != []


def test_the_comparison_runs_once_in_the_period_its_alerts_are_derived_from(declared: Recorder) -> None:
    minute, *rest = the_one(declared, CRONJOB)['spec']['schedule'].split()

    assert minute.isdecimal()
    assert rest == ['*'] * 4
    assert qui.rules_job(qbittorrent_app.NAME).period == dt.timedelta(hours=1)


# -- refusals --------------------------------------------------------------------


@pytest.mark.parametrize(
    'row',
    [
        pytest.param(Route('qb-watch', lan=REWRITE), id='at-home'),
        pytest.param(Route('qb-watch', internet=PROXIED), id='from-outside'),
        pytest.param(
            Route('qb-watch', internet=PROXIED, lan=Ungated('a test of the refusal'), gate=Gate.SESSION),
            id='at-home-beside-a-gate-outside',
        ),
    ],
)
def test_a_side_that_serves_seedwatchs_interface_with_no_gate_is_refused(row: Route) -> None:
    """It deletes torrents and asks nobody who they are, so each side it is reached at is behind the gate."""
    with pytest.raises(ValueError, match='with no gate'):
        _ = declare(watch=Exposure(routes=(row,)))


@pytest.mark.parametrize(
    ('peer', 'refusal'),
    [
        pytest.param(
            Port('qb-peer', 41234, conventions.Transports.TCP, internet=SiteForward()),
            'over TCP and over UDP',
            id='tcp',
        ),
        pytest.param(
            Port('qb-peer', 41234, conventions.Transports.TCP_AND_UDP, internet=Balancer()),
            "site's forward",
            id='balancer',
        ),
        pytest.param(
            Port('qb-peer', 41234, conventions.Transports.TCP_AND_UDP, lan=Vip('qb-peer')),
            "site's forward",
            id='home-alone',
        ),
    ],
)
def test_a_peer_port_other_than_both_transports_through_the_sites_forward_is_refused(peer: Port, refusal: str) -> None:
    with pytest.raises(ValueError, match=refusal):
        _ = declare(exposure=Exposure(routes=SERVER.routes, ports=(peer,)))


def test_an_exposure_other_than_one_route_and_one_peer_port_is_refused() -> None:
    with pytest.raises(ValueError, match='one name'):
        _ = declare(exposure=Exposure(routes=(*SERVER.routes, Route('qb-other', lan=REWRITE)), ports=(PEER,)))
    with pytest.raises(ValueError, match='one raw port'):
        _ = declare(exposure=Exposure(routes=SERVER.routes))
    with pytest.raises(ValueError, match='one route row alone'):
        _ = declare(
            watch=Exposure(routes=WATCH.routes, ports=(Port('qb-w', 1, conventions.Transports.TCP, lan=Vip('qb-w')),))
        )
