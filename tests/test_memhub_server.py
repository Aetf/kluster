"""The memory service over HTTP: what a call with no good token gets, and what each tool answers one that has it.

The service is its own ASGI application, over a directory of the case's own.
The issuer is a server on the loopback that publishes one key where Authelia
publishes its own, and the tokens are signed here with that key. A call is the
JSON-RPC request an MCP client posts, with no session before it.

Literals written here are contracts of others: Authelia's claims, the MCP
specification's requests and headers, and the names of RFC 9728's document.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import threading
import time
from collections.abc import Generator, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import packages_distributions, requires
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from packaging.requirements import Requirement
from starlette.testclient import TestClient

from kluster.components.apps.memhub import server
from kluster.components.apps.memhub.store import CUT, INDEX_FILE, Store

AUDIENCE = 'https://memory.example.org/notes'
CONNECTOR = 'a-connector'
RULES = '# Rules\n\nRead before you write.\n'
NOTE = '---\nname: a note\ndescription: what it says\n---\n\nThe body.\n'


@dataclass(frozen=True)
class Issuer:
    """An issuer's address and the key it signs with."""

    address: str
    key: rsa.RSAPrivateKey

    def token(self, changed: Mapping[str, object] | None = None, *, typ: str = 'at+jwt') -> str:
        """An access token as Authelia issues one, with the claims in `changed` in place of its own, `None` leaving one out."""
        now = int(time.time())  # noqa: TID251 -- the date: `fastmcp` holds a token to the real one
        claims = {
            'iss': self.address,
            'aud': [AUDIENCE],
            'client_id': CONNECTOR,
            'sub': 'a-person',
            'scp': ['openid', 'offline_access'],
            'iat': now,
            'exp': now + 600,
            **(changed or {}),
        }
        present = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(present, self.key, algorithm='RS256', headers={'kid': 'a-key', 'typ': typ})


@pytest.fixture(scope='module')
def issuer() -> Generator[Issuer]:
    key = rsa.generate_private_key(65537, 2048)
    published = {**RSAAlgorithm.to_jwk(key.public_key(), as_dict=True), 'kid': 'a-key', 'use': 'sig', 'alg': 'RS256'}

    class Keys(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = json.dumps({'keys': [published]}).encode()
            self.send_response(200 if self.path == '/jwks.json' else 404)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1', 0), Keys) as serving:
        threading.Thread(target=serving.serve_forever, daemon=True).start()
        yield Issuer(f'http://127.0.0.1:{serving.server_port}', key)
        serving.shutdown()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    directory = tmp_path / 'memory'
    directory.mkdir()
    (directory / 'rules.md').write_text(RULES)
    return directory


@pytest.fixture
def service(root: Path, issuer: Issuer) -> Generator[TestClient]:
    app = server.application(Store(root, rules='rules.md', deadline=3600), issuer=issuer.address, audience=AUDIENCE)
    with TestClient(app, base_url='https://memory.example.org') as client:
        yield client


def post(service: TestClient, token: str | None, tool: str, **arguments: object) -> Any:
    """The answer to one call of `tool`, as it came."""
    headers = {'Accept': 'application/json, text/event-stream'}
    if token is not None:
        headers['Authorization'] = f'Bearer {token}'
    request = {
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'tools/call',
        'params': {'name': tool, 'arguments': arguments},
    }
    return service.post(AUDIENCE, headers=headers, json=request)


def call(service: TestClient, token: str, tool: str, **arguments: object) -> dict[str, Any]:
    """What `tool` answered: the MCP result."""
    response = post(service, token, tool, **arguments)
    assert response.status_code == 200, response.text
    (event,) = re.findall(r'^data: (.+)$', response.text, re.MULTILINE)
    return json.loads(event)['result']


def told(result: dict[str, Any]) -> str:
    """The sentence of an answer that is an error."""
    assert result['isError'] is True
    return result['content'][0]['text']


# Without a good token


@pytest.mark.parametrize(
    'claims',
    [
        {'aud': ['https://another.example.org/notes']},
        {'aud': ['https://memory.example.org']},
        {'aud': None},
        {'iss': 'https://another.example.org'},
        {'iss': None},
        {'exp': 1},
        {'exp': None},
        {'client_id': None},
        {'client_id': ''},
    ],
    ids=lambda claims: json.dumps(claims) if 'exp' not in claims else f'exp {"past" if claims["exp"] else "missing"}',
)
def test_a_token_that_is_not_for_this_server_is_challenged_and_does_nothing(
    root: Path, service: TestClient, issuer: Issuer, claims: dict[str, object]
) -> None:
    response = post(service, issuer.token(claims), 'write', path='a.md', content=NOTE)

    assert response.status_code == 401
    assert 'scope="openid offline_access"' in response.headers['WWW-Authenticate']
    assert [path.name for path in root.iterdir()] == ['rules.md']


def test_a_token_another_key_signed_is_challenged(service: TestClient, issuer: Issuer) -> None:
    forged = Issuer(issuer.address, rsa.generate_private_key(65537, 2048)).token()

    assert post(service, forged, 'bootstrap').status_code == 401


def test_a_token_that_is_no_access_token_is_challenged(service: TestClient, issuer: Issuer) -> None:
    """The type is what RFC 9068 gives an access token, and an ID token carries another."""
    assert post(service, issuer.token(typ='JWT'), 'bootstrap').status_code == 401


def test_a_call_without_a_token_is_led_to_the_issuer(service: TestClient, issuer: Issuer) -> None:
    response = post(service, None, 'bootstrap')
    assert response.status_code == 401
    challenge = response.headers['WWW-Authenticate']
    assert 'scope="openid offline_access"' in challenge
    found = re.search(r'resource_metadata="([^"]+)"', challenge)
    assert found is not None

    metadata = service.get(found[1]).json()

    assert metadata['authorization_servers'] == [issuer.address]
    assert metadata['scopes_supported'] == ['openid', 'offline_access']
    # What the document says the resource is, is what a token has to be for.
    assert post(service, issuer.token({'aud': [metadata['resource']]}), 'bootstrap').status_code == 200


# With one


def test_a_surface_loads_the_memory_and_finds_reads_and_replaces_a_note(
    root: Path, service: TestClient, issuer: Issuer
) -> None:
    (root / 'a.md').write_text(NOTE)
    (root / 'a.sync-conflict-20261224-101010-ABCDEFG.md').write_text(NOTE)
    (root / 'rules.md').write_text(f'{RULES}@imported.md\n@missing.md\n')
    (root / 'imported.md').write_text('An imported rule.\n')
    token = issuer.token()

    loaded = call(service, token, 'bootstrap')['structuredContent']
    assert loaded == {
        'rules': f'{RULES}An imported rule.\n@missing.md\n',
        'files': ['rules.md', 'imported.md'],
        'left': [{'path': 'missing.md', 'why': 'there is no note missing.md'}],
        'index': '',
        'conflicts': ['a.sync-conflict-20261224-101010-ABCDEFG.md'],
        'notes': [{'path': 'a.md', 'name': 'a note', 'description': 'what it says'}],
        'omitted': 0,
    }

    (hit,) = call(service, token, 'search', query='body')['structuredContent']['hits']
    note = call(service, token, 'read', path=hit['path'])['structuredContent']
    assert note['content'] == NOTE

    replaced = NOTE.replace('body', 'text')
    written = call(service, token, 'write', path='a.md', content=replaced, expected_hash=note['hash'])
    again = call(service, token, 'read', path='a.md')['structuredContent']
    assert written['structuredContent']['hash'] == again['hash']
    assert (root / 'a.md').read_text() == again['content']
    assert 'The text.' in again['content']


def test_a_surface_gives_a_note_its_line_in_the_index_and_takes_both_away(
    root: Path, service: TestClient, issuer: Issuer
) -> None:
    (root / 'memory').mkdir()
    (root / INDEX_FILE).write_text('# Index\n')
    token = issuer.token()

    created = call(service, token, 'write', path='memory/a.md', content=NOTE)['structuredContent']
    loose = call(service, token, 'bootstrap')['structuredContent']
    line = '- [A note](a.md)\n'
    lined = call(service, token, 'edit', path=INDEX_FILE, old_text='# Index\n', new_text=f'# Index\n{line}')
    led = call(service, token, 'bootstrap')['structuredContent']
    deleted = call(service, token, 'delete', path='memory/a.md', expected_hash=created['hash'])['structuredContent']
    call(service, token, 'edit', path=INDEX_FILE, old_text=line, new_text='')

    assert created['todo']
    assert [each['path'] for each in loose['notes']] == ['memory/a.md']
    assert lined['structuredContent']['source'] is None
    assert (led['index'], led['notes']) == (f'# Index\n{line}', [])
    assert deleted == {'path': 'memory/a.md', 'linked_from': [INDEX_FILE]}
    assert (root / INDEX_FILE).read_text() == '# Index\n'
    assert not (root / 'memory' / 'a.md').exists()


@pytest.mark.parametrize(('lines', 'cut'), [(10, False), (300, True)], ids=['the notes', 'the index too'])
def test_an_answer_over_its_bound_loses_the_notes_first_then_the_index_and_nothing_of_the_rules(
    root: Path, service: TestClient, issuer: Issuer, monkeypatch: pytest.MonkeyPatch, lines: int, cut: bool
) -> None:
    monkeypatch.setattr(server, 'MAX_ANSWER', 3000)
    (root / 'rules.md').write_text(f'{RULES}@imported.md\n')
    (root / 'imported.md').write_text('"Quoted."\n' * 50)
    (root / 'memory').mkdir()
    index = 'A "line".\n' * lines
    (root / INDEX_FILE).write_text(index)
    paths = [f'{number}.md' for number in range(10, 60)]
    for path in paths:
        (root / path).write_text(NOTE)

    answer = call(service, issuer.token(), 'bootstrap')
    loaded = answer['structuredContent']

    assert len(answer['content'][0]['text']) <= 3000
    assert loaded['rules'] == RULES + '"Quoted."\n' * 50
    if cut:
        assert loaded['index'].endswith(CUT)
        assert index.startswith(loaded['index'].removesuffix(CUT))
    else:
        assert loaded['index'] == index
    kept = [each['path'] for each in loaded['notes']]
    assert bool(kept) is not cut
    assert kept == paths[: len(kept)]
    assert loaded['omitted'] == len(paths) - len(kept)


def test_a_file_without_front_matter_is_replaced_without_a_source(
    root: Path, service: TestClient, issuer: Issuer
) -> None:
    token = issuer.token()
    known = call(service, token, 'read', path='rules.md')['structuredContent']['hash']

    written = call(service, token, 'write', path='rules.md', content=f'{RULES}More.\n', expected_hash=known)

    assert written['structuredContent']['source'] is None
    assert (root / 'rules.md').read_text() == f'{RULES}More.\n'


@pytest.mark.parametrize('sent', [NOTE, NOTE.replace('---\n\n', 'source: another-connector\n---\n\n')])
def test_a_note_says_which_connector_wrote_it_whatever_it_was_sent_with(
    root: Path, service: TestClient, issuer: Issuer, sent: str
) -> None:
    written = call(service, issuer.token({'client_id': 'the-writer'}), 'write', path='a.md', content=sent)

    assert written['structuredContent']['source'] == 'the-writer'
    assert re.findall('^source: .*$', (root / 'a.md').read_text(), re.MULTILINE) == ['source: "the-writer"']


def test_what_an_edit_answers_lets_its_caller_change_no_text_it_has_not_read(
    root: Path, service: TestClient, issuer: Issuer
) -> None:
    (root / 'a.md').write_text(NOTE.replace('The body.', 'One. Two.'))
    a, b = issuer.token(), issuer.token({'client_id': 'another-connector'})

    known = call(service, a, 'read', path='a.md')['structuredContent']['hash']
    call(service, b, 'edit', path='a.md', old_text='Two.', new_text='Theirs.')
    edited = call(service, a, 'edit', path='a.md', old_text='One.', new_text='Mine.')
    refused = told(call(service, a, 'delete', path='a.md', expected_hash=known))

    # Whatever A was answered that could pass for a hash.
    held = {known, *re.findall('[0-9a-f]{64}', json.dumps(edited) + refused)}
    for each in held:
        told(call(service, a, 'write', path='a.md', content=NOTE, expected_hash=each))
        told(call(service, a, 'delete', path='a.md', expected_hash=each))
    assert 'Mine. Theirs.' in (root / 'a.md').read_text()


def test_a_call_in_a_session_the_server_does_not_know_is_answered(service: TestClient, issuer: Issuer) -> None:
    """A client that keeps its session's name across a restart of the server goes on."""
    service.headers['Mcp-Session-Id'] = 'from-before-a-restart'

    assert call(service, issuer.token(), 'read', path='rules.md')['structuredContent']['content'] == RULES


# Health


def test_health_says_whether_the_directory_answers_and_a_call_says_that_it_does_not(
    root: Path, service: TestClient, issuer: Issuer
) -> None:
    up = service.get(server.HEALTH_PATH)
    root.rename(root.with_name('away'))
    down = service.get(server.HEALTH_PATH)

    assert (up.status_code, down.status_code) == (200, 503)
    assert told(call(service, issuer.token(), 'bootstrap'))


# The program


@pytest.mark.parametrize(
    'audience',
    ['https://memory.example.org', 'https://memory.example.org/', f'{AUDIENCE}/', 'https://Memory.example.org/notes'],
)
def test_an_audience_the_metadata_would_spell_otherwise_is_refused(root: Path, audience: str) -> None:
    with pytest.raises(ValueError, match=re.escape(repr(audience))):
        server.application(
            Store(root, rules='rules.md', deadline=3600), issuer='https://auth.example.org', audience=audience
        )


def test_the_program_imports_nothing_the_image_does_not_carry() -> None:
    """The image is the interpreter and `fastmcp-slim[server]`, so what an import names is one of its own requirements."""
    carried = {'fastmcp-slim'} | {
        requirement.name.lower()
        for requirement in map(Requirement, requires('fastmcp-slim') or ())
        if requirement.marker is None or requirement.marker.evaluate({'extra': 'server'})
    }
    distributions = packages_distributions()
    imported = {
        name.partition('.')[0]
        for node in ast.walk(ast.parse(Path(server.__file__).read_text()))
        if isinstance(node, ast.Import | ast.ImportFrom) and not (isinstance(node, ast.ImportFrom) and node.level)
        for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''])
    }

    for name in imported - sys.stdlib_module_names:
        assert {distribution.lower() for distribution in distributions.get(name, ())} & carried, name
