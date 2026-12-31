"""The list of Sony's names the gateway's proxy serves, run in the image the gateway runs.

The rendered `Caddyfile` is run whole, by the pinned image's own `caddy`, whose
build adds plugins to the release. The container has no network but its
loopback, so nothing it does leaves the machine: its certificate issuance finds
no way out, which serving over plain HTTP does not wait for. GitHub's API is
a site block appended to the file, at the name the proxy asks it by, on a
certificate of the proxy's own local authority, which the container is told to
trust. What it answers has the shape GitHub's documentation gives for a file,
a directory and a symlink, with a file in base64 broken into lines of 60
characters: https://docs.github.com/en/rest/repos/contents#get-repository-content.

The image is arm64, so its `caddy` runs under `pinned_image.EMULATOR`. One
proxy serves every case. It keeps no answer of GitHub's, and asks again for
each list it is asked for, so a case sets what GitHub answers from then on.
"""

from __future__ import annotations

import base64
import json
import textwrap
import uuid
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import process_sessions
import pytest
from gateway_services import caddy
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, EMULATOR, EMULATOR_ARM64, pinned, pulled, require_podman
from pod_containers import ALONE, attached, joining, lay_in, podman

import kluster.components.gateway.container as container
from kluster import conventions

pytestmark = pytest.mark.images(pinned('static-site'), pinned('gateway-caddy'), EMULATOR)

WHY = "the gateway's proxy is run from the image it is pinned to"

#: Where the emulator's image is mounted in the proxy's container.
EMULATOR_ROOT = '/emulator'

#: Where the proxy's local authority writes its root, under the state
#: directory the declaration's environment names.
AUTHORITY = f'{container.CADDY_STATE}/caddy/pki/authorities/local/root.crt'

#: The name without which the proxy takes a list for a broken one, and two
#: more of the upstream's, one with a digit and one of a single label.
NAMES = ('playstation.net', 'sony', 'my-ps4.example')

#: Lines that are rules or templates and no name. The third would block its
#: name for everyone, and the last is a name once it is run as a template.
FOREIGN = (
    '||everyone.example^',
    '@@||www.sony.com^',
    '+.everyone.example^',
    '+.everyone.example^$client=~192.168.80.241',
    'everyone.example',
    '# +.everyone.example',
    '+.{{ "everyone.example" }}',
)

#: What asks GitHub for the file as it is, in place of the JSON around it.
RAW = 'application/vnd.github.raw'


#: What GitHub's API answers of one path, decoded: a mapping for a file and a
#: symlink, and one of these for each entry of a directory.
type Answer = Mapping[str, object] | Sequence[Mapping[str, object]]


def _file(lines: Sequence[str]) -> Answer:
    """A plain file of `lines`."""
    text = ''.join(f'{line}\n' for line in lines)
    content = textwrap.fill(base64.b64encode(text.encode()).decode(), 60) + '\n' if text else ''
    return {'type': 'file', 'encoding': 'base64', 'size': len(text), 'content': content}


def _directory(*names: str) -> Answer:
    """A directory that holds a file of each of `names`."""
    return [{'type': 'file', 'size': 0, 'name': name} for name in names]


def _symlink(target: str) -> Answer:
    """A symlink that leads to no file of the repository."""
    return {'type': 'symlink', 'target': target, 'size': len(target)}


#: Once run as a template, it closes the string it stands in and writes a
#: `content` of its own after it, which is a list that passes.
FORGED = '{{ printf `%c,%ccontent%c:%c%s` 34 34 34 34 (b64enc `+.playstation.net`) }}'


#: Where the stand-in for GitHub finds what it answers, a directory of the
#: case's side that a case writes. With no answer there, it hangs up.
GITHUB = '/github'
ANSWER = 'answer.json'


def _github() -> str:
    """The site block that stands in for GitHub's API.

    It answers the one question the proxy asks: the path, the branch, and the
    JSON form.
    """
    path, _, query = container.SONY_SOURCE_URI.partition('?')
    return f"""
https://{container.SONY_SOURCE_HOST} {{
	tls internal
	root * {GITHUB}
	@away not file /{ANSWER}
	@asked {{
		path {path}
		query {query}
		header Accept application/vnd.github+json
	}}
	handle @away {{
		abort
	}}
	handle @asked {{
		rewrite * /{ANSWER}
		file_server
	}}
	handle {{
		error 404
	}}
}}
"""


@dataclass(frozen=True)
class Proxy:
    """The proxy running, the container beside it to ask from, and the directory that holds GitHub's answer."""

    asker: str
    github: Path

    def upstream(self, answer: Answer | None) -> None:
        """GitHub answers `answer` for the list's path from here on, or nothing at all."""
        held = self.github / ANSWER
        if answer is None:
            held.unlink(missing_ok=True)
        else:
            _ = held.write_text(json.dumps(answer))


@pytest.fixture(scope='module')
def proxy(tmp_path_factory: pytest.TempPathFactory) -> Generator[Proxy]:
    require_podman(WHY)
    scratch = tmp_path_factory.mktemp('sony-list')
    github = scratch / 'github'
    github.mkdir()
    declared = caddy()
    name = f'sony-list-{uuid.uuid4().hex[:12]}'
    asker = f'{name}-asker'
    options = (
        '--rm',
        f'--timeout={CONTAINER_TIMEOUT}',
        '--label=kluster-test=test_sony_list',
        process_sessions.LOG_TO_FILE,
    )
    environment = {**declared.environment, 'SSL_CERT_FILE': AUTHORITY}
    with process_sessions.removing(name, asker, timeout=COMMAND_TIMEOUT):
        _ = podman(
            'run', '--detach', *options, *ALONE, '--name', asker,
            '--entrypoint=sleep', pulled(pinned('static-site')), str(CONTAINER_TIMEOUT),
        )  # fmt: skip
        _ = podman(
            'create', *options, *joining(asker), '--name', name,
            f'--add-host={container.SONY_SOURCE_HOST}:127.0.0.1',
            f'--mount=type=image,source={pulled(EMULATOR)},destination={EMULATOR_ROOT}',
            f'--mount=type=bind,source={github},destination={GITHUB},ro',
            f'--tmpfs={container.CADDY_STATE}',
            *(f'--env={variable}={value}' for variable, value in environment.items()),
            f'--entrypoint={EMULATOR_ROOT}/{EMULATOR_ARM64}',
            pulled(pinned('gateway-caddy')),
            '/usr/bin/caddy', 'caddy', 'run', '--config', container.CADDY_CONFIG,
        )  # fmt: skip
        lay_in(
            name,
            {
                container.CADDY_CONFIG: container.caddyfile(declared) + _github(),
                # The shape of a token the plugin accepts.
                container.CADDY_TOKEN_PATH: 'a' * 40,
            },
        )
        with attached(name, scratch):
            # The proxy's own redirect, which tells that it serves.
            _ = podman(
                'exec', asker, 'curl', '--silent', '--retry', '20', '--retry-connrefused', '--retry-delay', '1',
                '--header', f'Host: {conventions.gateway.CONTROLLER_BARE_NAME}', 'http://127.0.0.1/',
            )  # fmt: skip
            yield Proxy(asker, github)


def _served(asker: str) -> tuple[int, str]:
    """The status and the body of the list, asked as a resolver that would rather have GitHub's raw file."""
    answered = podman(
        'exec', asker, 'curl', '--silent', '--show-error', '--write-out', '\n%{http_code}',
        '--header', f'Host: {conventions.gateway.CADDY.address}', '--header', f'Accept: {RAW}',
        f'http://127.0.0.1{conventions.gateway.SONY_LIST_PATH}',
    )  # fmt: skip
    body, _, status = answered.rpartition('\n')
    return int(status), body


@pytest.mark.parametrize(
    'upstream',
    [
        pytest.param(_file([f'+.{name}' for name in NAMES]), id='good'),
        pytest.param(_file([*FOREIGN, *(f'+.{name}' for name in NAMES), *FOREIGN]), id='foreign rules in it'),
    ],
)
def test_every_line_served_blocks_a_name_of_the_upstreams_for_the_ps4_alone(upstream: Answer, proxy: Proxy) -> None:
    ps4 = '|'.join(str(interface.v4) for interface in conventions.PS4)

    proxy.upstream(upstream)
    status, body = _served(proxy.asker)

    assert status == 200
    assert body.split() == [f'||{name}^$client={ps4}' for name in NAMES]


@pytest.mark.parametrize(
    'upstream',
    [
        pytest.param(_file([]), id='empty'),
        pytest.param(_file([f'+.{name}' for name in NAMES[1:]]), id='without the one name'),
        pytest.param(_directory('{{ httpError 200 }}', '""{ httpError 200 }""'), id='a template in a name'),
        pytest.param(_symlink(FORGED), id='a template in the target of a link'),
        pytest.param(None, id='away'),
    ],
)
def test_a_list_that_is_none_is_an_error_and_no_line(upstream: Answer | None, proxy: Proxy) -> None:
    """A resolver that is answered an error keeps the list it has, and one that is answered anything else replaces it."""
    proxy.upstream(upstream)
    status, body = _served(proxy.asker)

    assert status >= 500
    assert not body
