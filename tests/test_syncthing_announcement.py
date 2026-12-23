"""The tripwire of the names syncthing announces without binding them (`components.apps.syncthing`, `_listen_addresses`).

The NAS's instance announces each name its peer port is dialed at through a
listen address that never binds, which upstream calls inadvertent
([syncthing#8445](https://github.com/syncthing/syncthing/issues/8445)), and
the discovery server keeps the name as it was announced. The case runs both
images as `Pulumi.yaml` pins them (`tests/pinned_image.py`): the instance, on the
configuration the component renders, announces to the server over the TLS a
device uses, and the case reads the server's record of it back.

The instance starts by its image's own entrypoint, where the pod starts it
through a script (`shell/index-ids.sh`) that runs the same program and adds
only a flag on its index. What it announces comes from its configuration.

The two share a network namespace with a loopback and nothing else. The
instance's hosts file resolves the discovery server's name to the loopback,
and each name the peer port is dialed at to an address of nobody's, which it
cannot bind, as it cannot bind the balancer's or the LAN VIP. The case changes
two things in the rendered configuration:

-   **It adds a control** (`CONTROL`), a listen address at a name that does
    bind. The control is announced whether or not an address that never bound
    is, so the server records the instance either way. The assertion on the
    names is reached only once that record stands, so it is red for
    syncthing's end of the lean and for nothing else. A server that keeps no
    name keeps no control either, and refuses the announcement whole. That
    ends at the wait for the record, whose failure gives the instance's
    `discoveryStatus`: `400 Bad Request` there is the server's end of the
    lean, and anything else is this case's arrangement to repair. A container
    that ends before it answers ends the wait on it too, with its log.
-   **It has the instance take the server's certificate unchecked**
    (`?insecure`), since the server makes up its own here.

The case takes about four seconds: the instance announces two seconds after its
last listener came up. Every wait is on what the two report, with
`control_plane.READY_TIMEOUT` as the stop-loss.
"""

from __future__ import annotations

import io
import json
import subprocess
import tarfile
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import process_sessions
import pulumi
import pytest
import pytest_asyncio
from apps_syncthing import DISCOVERY, PEER, declared
from control_plane import COMMAND_TIMEOUT, READY_TIMEOUT, podman, until
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Recorder, declaring, run_with
from pinned_image import CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman

from kluster.components.apps import stdiscosrv, syncthing
from kluster.components.apps.exposure import dialed_names

#: The label of a container the case starts, and so the census of what a run
#: has left: `podman ps --all --filter label=kluster-test=test_syncthing_announcement`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: The bound on the case, past the suite's own: the pulls of its two images,
#: and its waits for the server, for the instance and for its record.
CASE_TIMEOUT = 2 * PULL_TIMEOUT + 3 * READY_TIMEOUT

#: The listen address the case adds: at a name that resolves to the loopback,
#: which binds.
CONTROL = 'tcp://bound.example.invalid:22002'

#: An address of the documentation range (RFC 5737), which no interface holds.
NOBODYS = '203.0.113.1'

#: The instance's home here, and the key its REST API is asked with.
HOME = '/instance'
API_KEY = uuid.uuid4().hex


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def rendered() -> str:
    """The configuration the component renders for the exposure of `apps_syncthing`."""
    monitor = await run_with(Recorder(), stack='apps')
    pulumi.runtime.set_all_config(VERSIONS_CONFIG)
    async with declaring():
        _ = declared()
    (config_map,) = [
        it.inputs
        for it in monitor.of_type('kubernetes:core/v1:ConfigMap')
        if it.inputs['metadata']['namespace'] == syncthing.NAME
    ]
    return config_map['data']['config.xml']


def archive(config: bytes, hosts: str) -> bytes:
    """The instance's home, holding `config` and owned by its user, and its hosts file, as a tar stream."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as tar:
        home = tarfile.TarInfo(HOME.lstrip('/'))
        home.type, home.mode, home.uid, home.gid = tarfile.DIRTYPE, 0o700, syncthing.USER, syncthing.USER
        tar.addfile(home)
        file = tarfile.TarInfo(f'{home.name}/config.xml')
        file.size, file.mode, file.uid, file.gid = len(config), 0o600, syncthing.USER, syncthing.USER
        tar.addfile(file, io.BytesIO(config))
        resolved = tarfile.TarInfo('etc/hosts')
        resolved.size = len(hosts)
        tar.addfile(resolved, io.BytesIO(hosts.encode()))
    return stream.getvalue()


@dataclass(frozen=True)
class Started:
    """A container that was started, by its name, with the command attached to it, which ends when the container does."""

    name: str
    attached: process_sessions.Command
    log: Path
    """Where the attached command writes the container's output, which outlives the container's `--rm`."""

    def ran(self, *argv: str) -> bytes | None:
        """What `argv` prints inside the container, or `None` where it fails."""
        done = process_sessions.run(['podman', 'exec', self.name, *argv], timeout=COMMAND_TIMEOUT)
        return done.stdout if done.returncode == 0 else None

    def answered(self, argv: tuple[str, ...], what: str) -> bytes:
        """What `argv` prints once it succeeds, within the stop-loss; the miss, `what`, carries the container's last log lines.

        A container that has ended ends the wait.
        """
        found: list[bytes] = []

        def probe() -> bool:
            printed = self.ran(*argv)
            if printed is not None:
                found.append(printed)
                return True
            try:
                status = self.attached.wait(timeout=0)
            except subprocess.TimeoutExpired:
                return False
            raise AssertionError(f'{what}: its container ended with status {status}')

        try:
            until(probe, what)
        except AssertionError as missed:
            missed.add_note('\n'.join(self.log.read_text().splitlines()[-20:]))
            raise
        return found[0]


@contextmanager
def started(name: str, log: Path) -> Generator[Started]:
    """The container `name`, created already, started for as long as the block lasts; its removal is the caller's."""
    with (
        log.open('wb') as output,
        process_sessions.started(
            ['podman', 'start', '--attach', name], stdout=output, stderr=process_sessions.STDOUT
        ) as attached,
    ):
        yield Started(name, attached, log)


def curl(url: str) -> tuple[str, ...]:
    """The command that asks `url` inside the instance's container, and fails unless it answers a success."""
    return ('curl', '--silent', '--fail', '--insecure', f'--header=X-API-Key: {API_KEY}', url)


@pytest.mark.timeout(CASE_TIMEOUT)
def test_the_discovery_server_records_each_name_the_instance_announces_and_never_binds(
    rendered: str, tmp_path: Path
) -> None:
    """The lean: red once the pinned syncthing stops announcing a listener that never bound, or the pinned server stops keeping a name.

    A device with `dynamic` then no longer learns the names from the server;
    operations.md §2.6 says what follows.
    """
    require_podman('the tripwire runs the pinned syncthing and its discovery server')
    configuration = ET.fromstring(rendered)
    options = configuration.find('options')
    announce = configuration.find('options/globalAnnounceServer')
    assert options is not None
    assert announce is not None and announce.text is not None
    names = dialed_names(PEER)
    unbound = {
        it.text
        for it in options.findall('listenAddress')
        if it.text is not None and urlsplit(it.text).hostname in names
    }
    assert unbound, 'the component renders no address at a name, so the layer this holds is gone'
    hosts: Mapping[str | None, str] = {
        urlsplit(announce.text).hostname: '127.0.0.1',
        urlsplit(CONTROL).hostname: '127.0.0.1',
        **dict.fromkeys(names, NOBODYS),
    }
    ET.SubElement(options, 'listenAddress').text = CONTROL
    announce.text += '/?insecure'

    server_image, instance_image = pulled(pinned('stdiscosrv')), pulled(pinned('syncthing'))
    run = uuid.uuid4().hex[:12]
    server, instance = (f'kluster-test-{role}-{run}' for role in ('discovery', 'syncthing'))
    # No proxy of the caller's environment, which podman passes on by default.
    common = ['--rm', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}', process_sessions.LOG_TO_FILE,
              '--http-proxy=false']  # fmt: skip
    at = f'https://127.0.0.1:{DISCOVERY.port}'
    # The instance goes first: podman refuses to remove a container whose network another shares.
    with process_sessions.removing(instance, server, timeout=COMMAND_TIMEOUT):
        _ = podman(
            'create', f'--name={server}', *common, '--network=none', f'--user={stdiscosrv.USER}',
            f'--tmpfs={stdiscosrv.DATABASE}:mode=1777', server_image, f'--listen=:{DISCOVERY.port}',
        )  # fmt: skip
        _ = podman(
            'create', f'--name={instance}', *common, f'--network=container:{server}', '--no-hosts',
            f'--user={syncthing.USER}:{syncthing.USER}', f'--env=STGUIAPIKEY={API_KEY}', instance_image,
            f'--home={HOME}',
        )  # fmt: skip
        _ = process_sessions.run(
            ['podman', 'cp', '--archive=false', '-', f'{instance}:/'],
            input=archive(ET.tostring(configuration), ''.join(f'{ip} {name}\n' for name, ip in hosts.items())),
            timeout=COMMAND_TIMEOUT,
            check=True,
        )
        status = curl(f'http://127.0.0.1:{syncthing.GUI_PORT}/rest/system/status')
        with started(server, tmp_path / 'server.log') as serving:
            # An announcement that finds no server is made again only five minutes later.
            ping = ('wget', '-q', '-O', '-', '--no-check-certificate', f'{at}/ping')
            _ = serving.answered(ping, 'the discovery server did not answer')
            with started(instance, tmp_path / 'instance.log') as announcing:
                device = json.loads(announcing.answered(status, 'the instance did not answer'))['myID']
                try:
                    recorded = announcing.answered(
                        curl(f'{at}/?device={device}'), 'the server recorded no announcement of the instance'
                    )
                except AssertionError as missed:
                    said = json.loads(announcing.ran(*status) or b'{}')
                    missed.add_note(f"the instance's discoveryStatus: {said.get('discoveryStatus')}")
                    raise
                listeners = json.loads(announcing.answered(status, 'the instance did not answer'))[
                    'connectionServiceStatus'
                ]

    assert unbound <= set(json.loads(recorded)['addresses']), (
        f'the instance reports of its listeners at the names: { {it: listeners.get(it) for it in sorted(unbound)} }'
    )
    # The premise, from the instance's own report: the control bound, and no address at a dialed name did.
    assert {it for it in (CONTROL, *unbound) if listeners[it]['error'] is None} == {CONTROL}
