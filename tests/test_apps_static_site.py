"""The static sites, declared against mocks: the blog's shape with a git source, and the doors' with a NAS source.

Each site is declared with route rows, pins, a repository and a NAS path of
the test's own, so what is held is how the component composes what it is
handed. The blog's documents are matrix's delegation, rendered from the
census's `matrix` client, as the program hands them in. The server's
configuration is the one the declared ConfigMap carries, and the cases that
run the pinned images run it, and git-sync, as the declared pods would.

Literals written here are the upstream projects' contracts: git-sync's flags,
nginx's directives and answers, the Gateway API's filter and match spellings,
the Kubernetes and node-selector fields, the label the scheduler spreads pods
over, and the CORS header a browser reads.
"""

from __future__ import annotations

import io
import json
import re
import tarfile
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import process_sessions
import pytest
import pytest_asyncio
from apps_static_site import (
    BLOG,
    BLOG_ZONES,
    BRANCH,
    DOCUMENTS,
    DOORS_APEX,
    DOORS_ZONE,
    FRONTS,
    REPOSITORY,
    SERVER,
    SYNC,
)
from mock_monitor import AUTONAME_SUFFIX, Autonaming, Recorder, declaring, run_with
from node_selection import CLOUD, NODES, schedulable
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, pinned, pulled, require_podman

from kluster import conventions
from kluster.components.apps.static_site import GitSource, NasSource, StaticSite
from kluster.conventions.routes import PROXIED, Apex, Balancer, Device, Direct, Exposure, Held, Passthrough, Port, Route

DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'
VOLUME = 'kubernetes:core/v1:PersistentVolume'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'


#: The blog's shape with `www` held: a row whose name a legacy record holds.
HELD = Exposure(routes=(Apex(BLOG_ZONES), Held(Route('www', internet=PROXIED, zones=BLOG_ZONES))))

#: The doors: one apex, and two names in another zone, each with a directory
#: of its own.
DOORS = Exposure(
    routes=(
        Apex((DOORS_APEX,)),
        Route('games', internet=PROXIED, zones=(DOORS_ZONE,)),
        Route('game', internet=PROXIED, zones=(DOORS_ZONE,)),
    )
)
DIRECTORIES = {DOORS_APEX: 'door-a', f'games.{DOORS_ZONE}': 'door-b', f'game.{DOORS_ZONE}': 'door-c'}


NAS_PATH = 'Web/doors'


def declare_blog(**overrides: Any) -> StaticSite:
    arguments: dict[str, Any] = {
        'exposure': BLOG,
        'source': GitSource(REPOSITORY, BRANCH, SYNC),
        'image': SERVER,
        'fronts': FRONTS,
        'directories': {},
        'documents': DOCUMENTS,
    }
    return StaticSite('blog', **(arguments | overrides))


def declare_doors(**overrides: Any) -> StaticSite:
    arguments: dict[str, Any] = {
        'exposure': DOORS,
        'source': NasSource(NAS_PATH),
        'image': SERVER,
        'fronts': FRONTS,
        'directories': DIRECTORIES,
        'documents': {},
    }
    return StaticSite('doors', **(arguments | overrides))


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def blog() -> Recorder:
    """The blog's shape: a git source, its apex and `www` in two zones, and documents at the apex."""
    monitor = await run_with(Autonaming(), stack='apps')
    async with declaring():
        _ = declare_blog()
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def held() -> Recorder:
    """The blog's shape with its `www` row held."""
    monitor = await run_with(Autonaming(), stack='apps')
    async with declaring():
        _ = declare_blog(exposure=HELD)
    return monitor


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def doors() -> Recorder:
    """The doors' shape: a NAS source, three names, each with a directory of its own."""
    monitor = await run_with(Autonaming(), stack='apps')
    async with declaring():
        _ = declare_doors()
    return monitor


def the_one(monitor: Recorder, typ: str) -> dict[str, Any]:
    (found,) = [it.inputs for it in monitor.of_type(typ)]
    return found


def pod_of(monitor: Recorder) -> dict[str, Any]:
    return the_one(monitor, DEPLOYMENT)['spec']['template']['spec']


def container(monitor: Recorder, name: str, *, init: bool = False) -> dict[str, Any]:
    (found,) = [it for it in pod_of(monitor)['initContainers' if init else 'containers'] if it['name'] == name]
    return found


def volume(monitor: Recorder, name: str) -> dict[str, Any]:
    (found,) = [it for it in pod_of(monitor)['volumes'] if it['name'] == name]
    return found


def mount_of(entry: Mapping[str, Any], name: str) -> dict[str, Any]:
    (found,) = [it for it in entry['volumeMounts'] if it['name'] == name]
    return found


def flags(entry: Mapping[str, Any]) -> dict[str, str]:
    """A container's `--name=value` arguments, by name."""
    return dict(argument.removeprefix('--').partition('=')[::2] for argument in entry['args'])


def server_file(monitor: Recorder) -> tuple[str, str]:
    """The configuration the server reads, as its path in the server and its text: its ConfigMap's one file, where the server mounts it."""
    server = container(monitor, 'server')
    mount = mount_of(server, 'config')
    config = volume(monitor, mount['name'])
    (config_map,) = [
        it.inputs for it in monitor.of_type(CONFIG_MAP) if f'{it.name}-{AUTONAME_SUFFIX}' == config['configMap']['name']
    ]
    ((key, text),) = config_map['data'].items()
    return f'{mount["mountPath"]}/{key}', text


def server_configuration(monitor: Recorder) -> str:
    return server_file(monitor)[1]


def roots(monitor: Recorder) -> dict[str, str]:
    """Each name the configuration serves, and the root it reads from, as nginx resolves `server_name` to `root`."""
    found: dict[str, str] = {}
    for block in re.findall(r'server \{(.*?)\n\}', server_configuration(monitor), re.S):
        names = re.search(r'^\s*server_name ([^;]+);', block, re.M)
        root = re.search(r'^\s*root ([^;]+);', block, re.M)
        if names is not None and root is not None:
            found |= dict.fromkeys(names[1].split(), root[1])
    return found


# -- the git source ----------------------------------------------------------------


def test_a_git_source_syncs_its_branch_into_an_empty_directory_the_server_reads(blog: Recorder) -> None:
    """git-sync checks the branch out into an empty directory, once before the server starts and then beside it, and every name is read from behind its link."""
    first, sidecar = container(blog, 'first-sync', init=True), container(blog, 'sync')
    server = container(blog, 'server')
    content = mount_of(server, 'content')

    for sync in (first, sidecar):
        assert flags(sync)['repo'] == REPOSITORY
        assert flags(sync)['ref'] == BRANCH
        assert flags(sync)['root'].startswith(f'{mount_of(sync, "content")["mountPath"]}/')
        assert sync['image'] == str(SYNC)
    assert 'one-time' in flags(first)
    assert 'one-time' not in flags(sidecar)
    assert 'emptyDir' in volume(blog, 'content')
    under = flags(sidecar)['root'].removeprefix(mount_of(sidecar, 'content')['mountPath'])
    synced = f'{content["mountPath"]}{under}/{flags(sidecar)["link"]}'
    assert set(roots(blog).values()) == {synced}
    assert content.get('readOnly') is True


def test_a_git_source_runs_more_than_one_replica_one_per_node_wherever_the_scheduler_places_them(
    blog: Recorder,
) -> None:
    deployment = the_one(blog, DEPLOYMENT)
    labels = deployment['spec']['template']['metadata']['labels']
    (spread,) = pod_of(blog)['topologySpreadConstraints']

    assert deployment['spec']['replicas'] > 1
    assert spread['topologyKey'] == 'kubernetes.io/hostname'
    assert spread['maxSkew'] == 1
    assert spread['whenUnsatisfiable'] == 'DoNotSchedule'
    assert spread['labelSelector']['matchLabels'].items() <= labels.items()
    assert schedulable(pod_of(blog)) == set(NODES)


def test_a_failed_fetch_never_stops_the_sidecar(blog: Recorder) -> None:
    """A sidecar that exits makes the pod unready, and the content synced last is still served."""
    assert int(flags(container(blog, 'sync'))['max-failures']) < 0


# -- the NAS source ----------------------------------------------------------------


def test_a_nas_source_mounts_its_directory_read_only(doors: Recorder) -> None:
    server = container(doors, 'server')
    claim = volume(doors, mount_of(server, 'content')['name'])['persistentVolumeClaim']
    (persistent,) = [it.inputs for it in doors.of_type(VOLUME)]

    assert mount_of(server, 'content')['readOnly'] is True
    assert claim['readOnly'] is True
    assert persistent['spec']['nfs']['readOnly'] is True
    assert persistent['spec']['nfs']['path'].endswith(f'/{NAS_PATH}')
    assert persistent['spec']['claimRef']['name'] == claim['claimName']


def test_a_nas_source_runs_one_pod_at_the_home_site(doors: Recorder) -> None:
    """The export is reachable from home alone."""
    assert the_one(doors, DEPLOYMENT)['spec']['replicas'] == 1
    assert schedulable(pod_of(doors)) == set(NODES) - CLOUD


def test_each_name_is_read_from_its_own_directory(doors: Recorder) -> None:
    content = mount_of(container(doors, 'server'), 'content')['mountPath']

    assert roots(doors) == {name: f'{content}/{directory}' for name, directory in DIRECTORIES.items()}


# -- the documents -----------------------------------------------------------------


def response_headers(route: Mapping[str, Any]) -> list[tuple[list[Any], dict[str, Any]]]:
    """Each rule of `route` that modifies the response, with its matches and its modifier."""
    return [
        (rule.get('matches', []), item['responseHeaderModifier'])
        for rule in route['spec']['rules']
        for item in rule.get('filters', [])
        if item['type'] == 'ResponseHeaderModifier'
    ]


def test_the_cors_header_is_added_on_the_documents_paths_alone(blog: Recorder) -> None:
    """Every route rule that adds a header matches a document's path exactly, and every document's path is one."""
    modifying = [found for it in blog.of_type(HTTP_ROUTE) for found in response_headers(it.inputs)]
    matched = [match['path'] for matches, _ in modifying for match in matches]

    assert modifying
    assert all(matches for matches, _ in modifying)
    assert sorted(matched, key=lambda it: it['value']) == sorted(
        ({'type': 'Exact', 'value': path} for path in DOCUMENTS), key=lambda it: it['value']
    )
    for _, modifier in modifying:
        assert modifier == {'add': [{'name': 'Access-Control-Allow-Origin', 'value': '*'}]}


def test_the_documents_route_attaches_at_the_apex_listeners(blog: Recorder) -> None:
    (documents,) = [it.inputs for it in blog.of_type(HTTP_ROUTE) if response_headers(it.inputs)]

    (apex,) = [it.inputs for it in blog.of_type(HTTP_ROUTE) if it.inputs['metadata']['name'] == 'apex']

    assert documents['spec']['parentRefs'] == apex['spec']['parentRefs']
    assert documents['spec']['hostnames'] == apex['spec']['hostnames']


def test_the_documents_are_served_at_the_apex_alone(blog: Recorder) -> None:
    """The apex's server block serves each document from its ConfigMap's file; `www`'s serves none."""
    blocks = re.findall(r'server \{(.*?)\n\}', server_configuration(blog), re.S)
    (apex,) = [block for block in blocks if f'server_name {" ".join(BLOG_ZONES)};' in block]
    (www,) = [block for block in blocks if 'server_name www.' in block]
    mount = mount_of(container(blog, 'server'), 'documents')['mountPath']

    assert sorted(re.findall(r'location = (\S+) \{', apex)) == sorted(DOCUMENTS)
    assert f'root {mount};' in apex
    assert not re.findall(r'location = (\S+) \{', www)


def test_the_documents_reach_the_server_as_the_program_hands_them_in(blog: Recorder) -> None:
    """Each document's file, under the server's mount, holds its body."""
    mount = mount_of(container(blog, 'server'), 'documents')['mountPath']
    source = volume(blog, 'documents')['configMap']
    (config_map,) = [it.inputs for it in blog.of_type(CONFIG_MAP) if f'{it.name}-{AUTONAME_SUFFIX}' == source['name']]
    files = {f'{mount}/{item["path"]}': config_map['data'][item['key']] for item in source['items']}

    assert files == {f'{mount}{path}': body for path, body in DOCUMENTS.items()}


# -- what is refused ---------------------------------------------------------------


def test_documents_without_an_apex_are_refused() -> None:
    with pytest.raises(ValueError, match='no apex row'):
        _ = declare_blog(exposure=Exposure(routes=(Route('www', internet=PROXIED, zones=BLOG_ZONES),)))


def test_a_directory_for_a_name_no_row_serves_is_refused() -> None:
    with pytest.raises(ValueError, match='no route row serves'):
        _ = declare_doors(directories={**DIRECTORIES, 'elsewhere.example': 'door-d'})


@pytest.mark.parametrize('directory', ['../outside', '/absolute'], ids=['above the content', 'absolute'])
def test_a_directory_out_of_the_content_is_refused(directory: str) -> None:
    with pytest.raises(ValueError, match='the directory'):
        _ = declare_doors(directories={DOORS_APEX: directory})


@pytest.mark.asyncio
async def test_a_nas_path_above_the_export_is_refused_before_anything_registers() -> None:
    """The site's own refusal: `nas_claim`'s would come after the namespace had registered."""
    monitor = await run_with(Recorder(), stack='apps')

    with pytest.raises(ValueError, match='the NAS path'):
        async with declaring():
            _ = declare_doors(source=NasSource('../outside'))

    assert not monitor.declared


def test_a_raw_port_is_refused() -> None:
    exposure = Exposure(
        routes=BLOG.routes, ports=(Port('static', 8443, conventions.Transports.TCP, internet=Balancer()),)
    )

    with pytest.raises(ValueError, match='never at a raw port'):
        _ = declare_blog(exposure=exposure)


def test_a_device_is_refused() -> None:
    exposure = Exposure(
        routes=(Route('www', internet=PROXIED, zones=BLOG_ZONES),), device=Device(IPv4Address('192.0.2.10'), 80)
    )

    with pytest.raises(ValueError, match='or a device'):
        _ = declare_blog(exposure=exposure, documents={})


def test_a_passthrough_row_is_refused_before_anything_registers() -> None:
    """The site's own refusal, which `expose`'s would otherwise be, after the namespace and the pods had registered."""
    exposure = Exposure(routes=(*BLOG.routes, Passthrough('tls', internet=Direct('its own certificate'))))

    with pytest.raises(ValueError, match='holds no certificate'):
        _ = declare_blog(exposure=exposure)


@pytest.mark.parametrize(
    'path',
    ['.well-known/x', '/../x', '/x/'],
    ids=['a relative path', 'a path above the root', 'a directory'],
)
def test_a_document_that_is_no_file_under_the_root_is_refused(path: str) -> None:
    with pytest.raises(ValueError, match='the document'):
        _ = declare_blog(documents={path: '{}'})


@pytest.mark.parametrize('site', ['blog', 'doors', 'held'])
def test_every_name_a_route_forwards_has_a_server(site: str, request: pytest.FixtureRequest) -> None:
    """A name a route forwards and no server lists is answered by the default server, with a 404."""
    monitor: Recorder = request.getfixturevalue(site)
    hostnames = {name for it in monitor.of_type(HTTP_ROUTE) for name in it.inputs['spec']['hostnames']}

    assert hostnames
    assert set(roots(monitor)) == hostnames


# -- the pods ----------------------------------------------------------------------


@pytest.mark.parametrize('site', ['blog', 'doors'])
def test_every_container_meets_restricted_and_carries_limits(site: str, request: pytest.FixtureRequest) -> None:
    monitor: Recorder = request.getfixturevalue(site)
    pod = pod_of(monitor)
    containers = [*pod['containers'], *pod.get('initContainers', [])]

    assert pod['securityContext']['runAsNonRoot'] is True
    assert pod['securityContext']['seccompProfile'] == {'type': 'RuntimeDefault'}
    for entry in containers:
        context = entry['securityContext']
        assert context['runAsUser'] == int(context['runAsUser']) > 0
        assert context['allowPrivilegeEscalation'] is False
        assert context['readOnlyRootFilesystem'] is True
        assert context['capabilities'] == {'drop': ['ALL']}
        assert {'cpu', 'memory'} <= entry['resources']['limits'].keys()


# -- the pinned images, run as the pods run them ----------------------------------

#: The label a container started here carries, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_apps_static_site`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: Why these cases need podman.
WHY = 'the server and git-sync are run from the images they are pinned to'

#: What the default branch holds and what the synced one holds, told apart.
DEFAULT_PAGE = 'the default branch'
BRANCH_PAGE = 'the built branch'

#: The upstream repository, made in the sync's home before git-sync starts:
#: its default branch holds one page and `BRANCH` another. Then git-sync runs
#: with the declared container's arguments, everything under its root, `$2`,
#: is checked to be readable by another user, as the server is, and the page is
#: read back from the path the server's configuration names, `$1`.
SYNC_SCRIPT = f"""set -e
page="$1"; root="$2"; shift 2
git init -q -b main /tmp/upstream
cd /tmp/upstream
git config user.name test
git config user.email test@example.invalid
echo '{DEFAULT_PAGE}' > index.html
git add index.html
git commit -q -m default
git checkout -q -b {BRANCH}
echo '{BRANCH_PAGE}' > index.html
git commit -q -a -m built
git checkout -q main
cd /
/git-sync "$@" >&2
unreadable=$(bash -c '
shopt -s globstar dotglob nullglob
for path in "$1" "$1"/**; do
    [ -L "$path" ] && continue
    other=$(( $(stat -c %a "$path") % 10 ))
    if [ -d "$path" ]; then need=5; else need=4; fi
    [ $(( other & need )) -eq "$need" ] || echo "$path"
done' bash "$root")
if [ -n "$unreadable" ]; then
    echo "not readable by another user: $unreadable" >&2
    exit 1
fi
cat "$page"
"""


def archive(files: Mapping[str, str]) -> bytes:
    """A tar of `files`, owned by root and readable by all, as a ConfigMap's and a checkout's files are."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as tar:
        for path, text in files.items():
            content = text.encode()
            member = tarfile.TarInfo(path.lstrip('/'))
            member.size, member.mode = len(content), 0o644
            tar.addfile(member, io.BytesIO(content))
    return stream.getvalue()


def podman(*argv: str, input: bytes | None = None) -> str:  # noqa: A002 -- `subprocess.run`'s own name
    done = process_sessions.run(['podman', *argv], input=input, timeout=COMMAND_TIMEOUT, check=True)
    return done.stdout.decode()


def as_declared(monitor: Recorder, entry: Mapping[str, Any], name: str, *, laid: str | None = None) -> list[str]:
    """`podman create` options that run `entry` as the declared pod runs it: its user, a read-only root, and an empty directory as a tmpfs.

    `laid` is the mount the case lays files into rather than leaving empty.
    """
    empty = {it['name'] for it in pod_of(monitor)['volumes'] if 'emptyDir' in it}
    context = entry['securityContext']
    return [
        'create',
        '--rm',
        f'--timeout={CONTAINER_TIMEOUT}',
        f'--label={LABEL}',
        process_sessions.LOG_TO_FILE,
        f'--name={name}',
        '--network=none',
        '--read-only',
        '--read-only-tmpfs=false',
        '--cap-drop=all',
        '--security-opt=no-new-privileges',
        f'--user={int(context["runAsUser"])}:{int(context["runAsGroup"])}',
        *(
            f'--tmpfs={mount["mountPath"]}:mode=1777'
            for mount in entry['volumeMounts']
            if mount['name'] in empty and mount['mountPath'] != laid
        ),
    ]


def test_the_pinned_sync_checks_the_branch_out_where_the_server_reads_it(blog: Recorder) -> None:
    """The first sync's arguments, run by the pinned git-sync, put the branch's page, not the default branch's, at the path the server's root names.

    The server and the sync mount one volume, so a root under the server's
    mount is that path under the sync's.
    """
    require_podman(WHY)
    first = container(blog, 'first-sync', init=True)
    server_mount = mount_of(container(blog, 'server'), 'content')['mountPath']
    sync_mount = mount_of(first, 'content')['mountPath']
    root = roots(blog)[BLOG_ZONES[0]]
    page = f'{sync_mount}{root.removeprefix(server_mount)}/index.html'
    image = pulled(pinned('static-site-git-sync'))
    name = f'kluster-test-static-site-sync-{uuid.uuid4().hex[:12]}'

    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        _ = podman(
            *as_declared(blog, first, name),
            f'--entrypoint={json.dumps(["sh", "-c", SYNC_SCRIPT, "sh"])}',
            image,
            page,
            flags(first)['root'],
            *first['args'],
        )
        read = podman('start', '--attach', name)

    assert read.strip() == BRANCH_PAGE


#: How long one request may take: a stop-loss. A request past it reads as
#: status 0, and `ask` prints curl's status for it, 28. The exec's own bound,
#: `COMMAND_TIMEOUT`, is shorter than every request of a case running into this
#: one: it then ends the exec, and the case, with no answer at all.
ANSWER_TIMEOUT = 10

#: Waits until the server takes a connection, whatever it answers, then asks
#: every request `$@` names. curl's status 7 is a connection refused. Its status
#: for the requests is the last one's alone, so it is dropped.
ASK_SCRIPT = f"""while curl --silent --noproxy '*' --max-time {ANSWER_TIMEOUT} --output /dev/null http://127.0.0.1:8080/
    [ $? -eq 7 ]
do sleep 0.1; done
curl "$@" || true
"""


@dataclass(frozen=True)
class Answer:
    """What the server answered a request: its status, its content type, its `Location` as it was sent, and its body.

    The status is 0 where no answer came, or none came whole.
    """

    status: int
    kind: str
    location: str
    body: str


def ask(name: str, *urls: str) -> dict[str, Answer]:
    """The server's answer to each of `urls`, by its URL, all asked in one `podman exec`.

    Every request goes to the server on its own loopback, whatever host its
    URL names, and that host is the `Host` it carries. After each answer curl
    writes a line that opens with a mark and names the answer's URL. The mark
    is drawn for the call and is sent to no server, so no answer holds it. An
    answer that did not come whole is printed with curl's status, which says why.
    """
    mark = uuid.uuid4().hex
    fields = ('%{url}', '%{exitcode}', '%{http_code}', '%{content_type}', '%header{location}')
    said = podman(
        'exec', name, 'sh', '-c', ASK_SCRIPT, 'sh', '--silent', '--max-time', str(ANSWER_TIMEOUT),
        '--noproxy', '*', '--connect-to', '::127.0.0.1:8080', '--write-out', mark + '\t'.join(fields) + '\n', *urls,
    )  # fmt: skip
    answers: dict[str, Answer] = {}
    for body, line in re.findall(rf'(.*?){mark}([^\n]*)\n', said, re.DOTALL):
        url, ended, code, kind, location = line.split('\t')
        if ended != '0':
            print(f'{url}: no whole answer, curl exited {ended}')
        answers[url] = Answer(int(code) if ended == '0' else 0, kind, location, body)
    return answers


def served(monitor: Recorder, content: Mapping[str, str]) -> dict[str, str]:
    """The server's files as the pod mounts them: the configuration, the documents, and `content` under its mount."""
    server = container(monitor, 'server')
    files = dict([server_file(monitor)])
    if any(it['name'] == 'documents' for it in server['volumeMounts']):
        mount = mount_of(server, 'documents')['mountPath']
        source = volume(monitor, 'documents')['configMap']
        (config_map,) = [
            it.inputs for it in monitor.of_type(CONFIG_MAP) if f'{it.name}-{AUTONAME_SUFFIX}' == source['name']
        ]
        files |= {f'{mount}/{item["path"]}': config_map['data'][item['key']] for item in source['items']}
    return files | dict(content)


def test_the_pinned_server_answers_each_name_from_its_own_directory(doors: Recorder) -> None:
    """Each name reads its own directory, a name no site serves is refused, and the probe is answered.

    A directory asked for without its trailing slash is redirected by its path
    alone: the client reached the server through a Gateway, on another scheme
    and port than the server's own.
    """
    require_podman(WHY)
    server = container(doors, 'server')
    content = mount_of(server, 'content')['mountPath']
    pages = {f'{content}/{directory}/index.html': name for name, directory in DIRECTORIES.items()}
    pages[f'{content}/{DIRECTORIES[DOORS_APEX]}/sub/index.html'] = 'below'
    image = pulled(pinned('static-site'))
    name = f'kluster-test-static-site-doors-{uuid.uuid4().hex[:12]}'
    sites = {f'http://{host}/': host for host in DIRECTORIES}
    stranger = 'http://elsewhere.example/'
    probe = f'http://127.0.0.1{server["readinessProbe"]["httpGet"]["path"]}'
    slashless = f'http://{DOORS_APEX}/sub'

    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        _ = podman(*as_declared(doors, server, name, laid=content), image)
        _ = podman('cp', '--archive=false', '-', f'{name}:/', input=archive(served(doors, pages)))
        _ = podman('start', name)
        answers = ask(name, *sites, stranger, probe, slashless)

    assert (answers[slashless].status, answers[slashless].location) == (301, '/sub/')
    assert {url: (answers[url].status, answers[url].body) for url in sites} == {
        url: (200, host) for url, host in sites.items()
    }
    assert answers[stranger].status == 404
    assert 200 <= answers[probe].status < 400


@pytest.fixture(scope='module')
def blog_server(blog: Recorder) -> Iterator[str]:
    """The blog's pinned server, run over a checkout as git-sync lays one, by its container's name.

    The checkout has a `.git` file at its root and at a submodule's, each
    naming the repository by a path relative to itself. Beside them is a
    clone, as a directory a NAS source holds may be, whose `.git` is a
    directory, and a directory whose name opens with `.git`. The cases share
    the server and only read from it: its root is read-only, and its files are
    all laid before it starts.
    """
    require_podman(WHY)
    server = container(blog, 'server')
    root = roots(blog)[BLOG_ZONES[0]]
    gitdir = f'gitdir: ../../.git/worktrees/{"0" * 40}\n'
    pages = {
        f'{root}/index.html': 'the blog',
        f'{root}/404.html': 'not here',
        f'{root}/.git': gitdir,
        f'{root}/theme/.git': gitdir,
        f'{root}/clone/.git/config': '[core]',
        f'{root}/.github/index.html': 'beside it',
    }
    image = pulled(pinned('static-site'))
    name = f'kluster-test-static-site-blog-{uuid.uuid4().hex[:12]}'

    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        _ = podman(*as_declared(blog, server, name, laid=mount_of(server, 'content')['mountPath']), image)
        _ = podman('cp', '--archive=false', '-', f'{name}:/', input=archive(served(blog, pages)))
        _ = podman('start', name)
        yield name


def test_the_pinned_server_serves_the_documents_as_json_at_the_apex_alone(blog_server: str) -> None:
    """The apex answers each document's path with its body as JSON; `www` reads its path from the content, which has none."""
    documents = {f'http://{BLOG_ZONES[0]}{path}': text for path, text in DOCUMENTS.items()}
    at_www = [f'http://www.{BLOG_ZONES[0]}{path}' for path in DOCUMENTS]
    page = f'http://www.{BLOG_ZONES[1]}/'

    answers = ask(blog_server, *documents, *at_www, page)

    for url, text in documents.items():
        assert (answers[url].status, answers[url].kind) == (200, 'application/json')
        assert json.loads(answers[url].body) == json.loads(text)
    assert {url: (answers[url].status, answers[url].body) for url in at_www} == dict.fromkeys(at_www, (404, 'not here'))
    assert (answers[page].status, answers[page].body) == (200, 'the blog')


def test_the_pinned_server_answers_no_git_file_or_directory(blog_server: str) -> None:
    """A checkout's `.git` file, a submodule's, and a path under a clone's `.git` directory, are each answered as a missing page is.

    A name beside `.git` is the content's, and is served.
    """
    refused = [f'http://{BLOG_ZONES[0]}{path}' for path in ('/.git', '/theme/.git', '/clone/.git/config')]
    beside = f'http://{BLOG_ZONES[0]}/.github/'

    answers = ask(blog_server, *refused, beside)

    assert {url: (answers[url].status, answers[url].body) for url in refused} == dict.fromkeys(
        refused, (404, 'not here')
    )
    assert (answers[beside].status, answers[beside].body) == (200, 'beside it')
