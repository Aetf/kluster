"""The commenter, run on a local port between a receiver stand-in and a GitHub stand-in, each on the wire.

The commenter is the program itself (`kluster.components.monitoring.commenter`),
built from its command line as its container runs it and serving on a port
of its own, with PyGithub, which the image carries, making its requests. The
receiver stand-in does what the receiver does with a post that succeeds: it
finds the alert's issue by the hash of its label set, opens one where none
holds it, and writes the body, which ends in the receiver's hash line, the
hidden line holding the hash. The GitHub stand-in holds the repository's issues and their
comments, answers the search, the reads and the comment the commenter makes,
and mints the installation token only for a JWT the App's key signed, which
every other request must then carry.

Which body the receiver writes for a post, and that the commenter's hash and
marker are the receiver's, are held through the receiver's own image
(`tests/test_issue_templates.py`); here the stand-in writes a body of the same
shape.

Literals written here are contracts of others: alertmanager's webhook body,
the receiver's query, its labels naming a repository and its hash line (`pkg/notifier/github.go` at
alertmanager-to-github v0.3.2), and GitHub's REST paths, fields and token
types.
"""

from __future__ import annotations

import ast
import base64
import datetime as dt
import json
import os
import re
import signal
import socket
import socketserver
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import process_sessions
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pinned_image import COMMAND_TIMEOUT

from kluster.components.monitoring import commenter

APP_ID = 1234
INSTALLATION_ID = 5678
TOKEN = 'ghs_an-installation-token'
OWNER = 'an-owner'
REPO = 'a-repo'
KEY_VARIABLE = 'THE_APP_KEY'

#: The path alertmanager posts at: the receiver's, with the repository in the query.
PATH = f'/v1/webhook?{urllib.parse.urlencode({"owner": OWNER, "repo": REPO})}'

#: A firing before this one, which opened the issue, one between them, and
#: this firing's start as alertmanager posts it, to the nanosecond.
EARLIER = dt.datetime(2026, 12, 13, 1, 5, 7, tzinfo=dt.UTC)
BETWEEN = dt.datetime(2026, 12, 13, 18, 30, 0, tzinfo=dt.UTC)
STARTS_AT = '2026-12-14T02:50:13.123456789Z'
START = dt.datetime(2026, 12, 14, 2, 50, 13, tzinfo=dt.UTC)

SUMMARY = 'hath/hath-0/hath 容器反复重启'
READING = '2 小时内重启 3 次'


def payload(
    status: str = 'firing',
    starts_at: str = STARTS_AT,
    tier: str = 'routine',
    alertname: str = 'ContainerRestartLoop',
    extra: dict[str, str] | None = None,
) -> dict[str, Any]:
    """alertmanager's post of one alert, its group's labels the alert's own, `extra` among them."""
    labels = {
        'alertname': alertname,
        'tier': tier,
        'namespace': 'hath',
        'pod': 'hath-0',
        'container': 'hath',
        **(extra or {}),
    }
    annotations = {
        'summary': SUMMARY,
        'meaning': '这个容器 2 小时内重启了不止一次，它的服务时有时无。',
        'first_step': '看 pod 的事件和上一次运行的日志。',
        'reading': READING,
        'playbook': 'docs/operations.md §13.1',
        'playbook_url': 'https://example.invalid/docs/operations.md#131',
    }
    return {
        'version': '4',
        'groupKey': 'a-group-key',
        'truncatedAlerts': 0,
        'status': status,
        'receiver': 'a-receiver',
        'groupLabels': labels,
        'commonLabels': labels,
        'commonAnnotations': annotations,
        'externalURL': 'http://an-alertmanager',
        'alerts': [
            {
                'status': status,
                'labels': labels,
                'annotations': annotations,
                'startsAt': starts_at,
                'endsAt': '0001-01-01T00:00:00Z',
                'generatorURL': 'http://a-vmalert',
                'fingerprint': 'a-fingerprint',
            }
        ],
    }


def rendered(post: dict[str, Any]) -> str:
    """The body the receiver writes for `post`: the template's shape, then the receiver's hash line."""
    annotations = post['commonAnnotations']
    (alert,) = post['alerts']
    start = dt.datetime.fromisoformat(alert['startsAt'])
    labels = ''.join(f'- `{name}`: `{value}`\n' for name, value in sorted(post['commonLabels'].items()))
    return (
        f'**{annotations["summary"]}**\n\n'
        f'{annotations["meaning"]}\n\n'
        f'**先做**：{annotations["first_step"]}\n\n'
        f'{annotations["reading"]} · 开始于 {start:%Y-%m-%d %H:%M} UTC · '
        f'[处理步骤 §13.1]({annotations["playbook_url"]})\n\n'
        f'{commenter.firing_marker(start)}\n\n'
        f'标签：\n\n{labels}'
        f'\n<!-- (UNIQUE ALERT ID, DO NOT MODIFY: {commenter.alert_id(post["groupLabels"])} ) -->\n'
    )


# -- GitHub ----------------------------------------------------------------------------


@dataclass
class Issue:
    """An issue as GitHub holds it: when it was created, its body and its comments' bodies."""

    number: int
    created_at: dt.datetime
    body: str
    comments: list[str] = field(default_factory=list)


@dataclass
class GitHub:
    """The repository's issues, and what the commenter asked of GitHub.

    `searchable` false is a search whose index does not show the issues yet;
    `refuses_comments` answers a comment as GitHub answers a token without the
    permission.
    """

    key: rsa.RSAPublicKey
    issues: dict[int, Issue] = field(default_factory=dict)
    searchable: bool = True
    refuses_comments: bool = False
    requests: list[str] = field(default_factory=list)

    def holding(self, alert_id: str) -> list[Issue]:
        return [issue for issue in self.issues.values() if alert_id in issue.body]


def _unpadded(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def _signed_by_the_app(authorization: str, key: rsa.RSAPublicKey) -> bool:
    """Whether `authorization` carries a JWT the App's key signed, which names the App as its issuer."""
    scheme, _, jwt = authorization.partition(' ')
    if scheme != 'Bearer' or jwt.count('.') != 2:
        return False
    header, claims, signature = jwt.split('.')
    try:
        key.verify(_unpadded(signature), f'{header}.{claims}'.encode(), padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        return False
    return str(json.loads(_unpadded(claims))['iss']) == str(APP_ID)


@pytest.fixture(scope='module')
def app_key() -> rsa.RSAPrivateKey:
    """The App's private key."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def github(app_key: rsa.RSAPrivateKey) -> Generator[tuple[GitHub, str]]:
    """GitHub, on a local port: the repository's issues, and its address."""
    held = GitHub(app_key.public_key())
    issues_path = re.compile(rf'/repos/{OWNER}/{REPO}/issues/(\d+)(/comments)?')

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if not self._authorized():
                return
            url = urllib.parse.urlsplit(self.path)
            if url.path == '/search/issues':
                (query,) = urllib.parse.parse_qs(url.query)['q']
                found = re.fullmatch(rf'repo:{OWNER}/{REPO} is:issue "([0-9a-f]{{64}})"', query)
                assert found, query
                items = held.holding(found[1]) if held.searchable else []
                ordered = sorted(items, key=lambda it: it.created_at, reverse=True)
                self._reply(
                    200,
                    {
                        'total_count': len(items),
                        'incomplete_results': False,
                        'items': [self._issue(it) for it in ordered],
                    },
                )
                return
            matched = issues_path.fullmatch(url.path)
            assert matched, url.path
            issue = held.issues[int(matched[1])]
            if matched[2]:
                self._reply(200, [self._comment(issue, index, body) for index, body in enumerate(issue.comments)])
            else:
                self._reply(200, self._issue(issue))

        def do_POST(self) -> None:
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])) or b'{}')
            if self.path == f'/app/installations/{INSTALLATION_ID}/access_tokens':
                held.requests.append(f'POST {self.path}')
                if not _signed_by_the_app(self.headers.get('Authorization', ''), held.key):
                    self._reply(401, {'message': 'A JSON web token could not be decoded'})
                    return
                self._reply(201, {'token': TOKEN, 'expires_at': '2099-01-01T00:00:00Z'})
                return
            if not self._authorized():
                return
            matched = issues_path.fullmatch(self.path)
            assert matched and matched[2], self.path
            issue = held.issues[int(matched[1])]
            if held.refuses_comments:
                self._reply(403, {'message': 'Resource not accessible by integration'})
                return
            issue.comments.append(data['body'])
            self._reply(201, self._comment(issue, len(issue.comments) - 1, data['body']))

        def _authorized(self) -> bool:
            held.requests.append(f'{self.command} {self.path}')
            if self.headers.get('Authorization') == f'token {TOKEN}':
                return True
            self._reply(401, {'message': 'Bad credentials'})
            return False

        def _base(self) -> str:
            """The address the request was made to, which the URLs GitHub answers with are on."""
            return f'http://{self.headers["Host"]}'

        def _issue(self, issue: Issue) -> dict[str, Any]:
            url = f'{self._base()}/repos/{OWNER}/{REPO}/issues/{issue.number}'
            return {
                'id': issue.number,
                'number': issue.number,
                'url': url,
                'comments_url': f'{url}/comments',
                'title': f'{SUMMARY}（ContainerRestartLoop）',
                'state': 'open',
                'body': issue.body,
                'comments': len(issue.comments),
                'created_at': f'{issue.created_at:%Y-%m-%dT%H:%M:%SZ}',
            }

        def _comment(self, issue: Issue, index: int, body: str) -> dict[str, Any]:
            url = f'{self._base()}/repos/{OWNER}/{REPO}/issues/comments/{issue.number * 1000 + index}'
            return {'id': issue.number * 1000 + index, 'url': url, 'body': body}

        def _reply(self, status: int, answer: object) -> None:
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's parameter name
            pass

    with _serving(ThreadingHTTPServer(('127.0.0.1', 0), Handler)) as address:
        yield held, address


# -- The receiver ----------------------------------------------------------------------


@dataclass
class Receiver:
    """What the receiver was posted, and how it answers.

    `status` other than 200 answers every post so, writing nothing. With
    `writes` false, a post that succeeds writes nothing either: GitHub's
    search then returns an issue the receiver did not write. An issue it
    opens is created at `opened_at`. `relayed` is called once a post has
    arrived, before it is answered.
    """

    github: GitHub
    status: int = 200
    writes: bool = True
    opened_at: dt.datetime = START + dt.timedelta(seconds=30)
    posts: list[tuple[str, str, bytes]] = field(default_factory=list)
    relayed: Callable[[], None] = lambda: None


@pytest.fixture
def receiver(github: tuple[GitHub, str]) -> Generator[tuple[Receiver, str]]:
    """The issue receiver, on a local port: what it was posted, and its address."""
    held = Receiver(github[0])

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers['Content-Length']))
            held.posts.append((self.path, self.headers['Content-Type'], body))
            held.relayed()
            if held.status != 200:
                self._reply(held.status, {'error': f'the receiver answers {held.status}'})
                return
            post = json.loads(body)
            if held.writes:
                issues = held.github.holding(commenter.alert_id(post['groupLabels']))
                if issues:
                    issue = max(issues, key=lambda it: it.created_at)
                else:
                    issue = Issue(len(held.github.issues) + 1, held.opened_at, '')
                    held.github.issues[issue.number] = issue
                issue.body = rendered(post)
            self._reply(200, {})

        def _reply(self, status: int, answer: object) -> None:
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's parameter name
            pass

    with _serving(ThreadingHTTPServer(('127.0.0.1', 0), Handler)) as address:
        yield held, address


# -- The commenter ---------------------------------------------------------------------


#: How often a server here looks for its shutdown: the wait a case's teardown
#: spends per server, which nothing asserts on.
POLL_INTERVAL = 0.02


class _serving:
    """`server` served on a thread: its address while it serves, and shut down after."""

    def __init__(self, server: socketserver.TCPServer) -> None:
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, args=(POLL_INTERVAL,), daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        return f'http://127.0.0.1:{self.server.server_address[1]}'

    def __exit__(self, *_: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def _arguments(receiver: str, github: str) -> list[str]:
    """The commenter's command line between the two stand-ins, on a port the kernel picks."""
    return [
        '--port=0',
        f'--receiver={receiver}',
        f'--github-app-id={APP_ID}',
        f'--github-app-installation-id={INSTALLATION_ID}',
        f'--key-variable={KEY_VARIABLE}',
        f'--github-api={github}',
        '--except-label=tier=heartbeat',
    ]


def _pem(app_key: rsa.RSAPrivateKey) -> str:
    return app_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def _commenter(app_key: rsa.RSAPrivateKey, receiver: str, github: str) -> socketserver.TCPServer:
    return commenter.server(_arguments(receiver, github), {KEY_VARIABLE: _pem(app_key)})


@pytest.fixture
def direct(monkeypatch: pytest.MonkeyPatch) -> None:
    """No proxy between the commenter and the stand-ins: the variables a session may carry are unset."""
    for variable in ('ALL_PROXY', 'all_proxy', 'HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy'):
        monkeypatch.delenv(variable, raising=False)


@pytest.fixture
def posting(
    app_key: rsa.RSAPrivateKey, receiver: tuple[Receiver, str], github: tuple[GitHub, str], direct: None
) -> Generator[str]:
    """The commenter's address, serving between the two stand-ins."""
    del direct
    with _serving(_commenter(app_key, receiver[1], github[1])) as address:
        yield address


def post(
    address: str, body: dict[str, Any], *, path: str = PATH, content_type: str = 'application/json'
) -> tuple[int, bytes]:
    """alertmanager's post of `body` at `path`, as `content_type`: the status and the body of the answer."""
    request = urllib.request.Request(
        f'{address}{path}', data=json.dumps(body).encode(), headers={'Content-Type': content_type}, method='POST'
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.read()


def _opened_earlier(github: GitHub) -> Issue:
    """The alert's issue, opened at an earlier firing, its body that firing's."""
    issue = Issue(1, EARLIER + dt.timedelta(seconds=40), rendered(payload(starts_at=f'{EARLIER:%Y-%m-%dT%H:%M:%SZ}')))
    github.issues[issue.number] = issue
    return issue


# -- A recurrence ----------------------------------------------------------------------


def test_a_recurrence_is_relayed_and_commented_once_with_the_head_of_the_body(
    posting: str, receiver: tuple[Receiver, str], github: tuple[GitHub, str]
) -> None:
    """A firing that starts after its issue was opened is commented after the receiver's write, and its repeat is not.

    The receiver is posted what alertmanager posted, at the same path and
    query and as the same type, which is not the one the commenter assumes
    of a post that names none. The comment is the body the receiver wrote up
    to and including the firing's marker, so what the alert says and its
    playbook, without the receiver's hash line.
    """
    held, _ = github
    issue = _opened_earlier(held)
    firing = payload()
    content_type = 'application/json; charset=utf-8'

    status, _ = post(posting, firing, content_type=content_type)

    assert status == 200
    assert receiver[0].posts == [(PATH, content_type, json.dumps(firing).encode())]
    (comment,) = issue.comments
    marker = commenter.firing_marker(START)
    assert issue.body.startswith(comment)
    assert SUMMARY in comment
    assert READING in comment
    assert comment.endswith(marker)
    assert commenter.alert_id(firing['groupLabels']) not in comment

    status, _ = post(posting, firing)

    assert status == 200
    assert issue.comments == [comment]


def test_each_recurrence_is_commented_beside_the_comments_the_issue_holds(
    posting: str, github: tuple[GitHub, str]
) -> None:
    """A firing with a new start is commented on an issue that holds a human's comment and an earlier firing's."""
    held, _ = github
    issue = _opened_earlier(held)
    issue.comments.append('Silenced while the node is drained.')

    for start in (BETWEEN, START):
        status, _ = post(posting, payload(starts_at=f'{start:%Y-%m-%dT%H:%M:%SZ}'))
        assert status == 200

    human, between, now = issue.comments
    assert human == 'Silenced while the node is drained.'
    assert between.endswith(commenter.firing_marker(BETWEEN))
    assert now.endswith(commenter.firing_marker(START))


def test_a_recurrence_is_found_in_the_repository_its_labels_name_over_the_query(
    posting: str, github: tuple[GitHub, str]
) -> None:
    """The receiver writes the issue where the post's `atg_owner` and `atg_repo` labels say, and the commenter reads it there."""
    held, _ = github
    named = {'atg_owner': OWNER, 'atg_repo': REPO}
    issue = Issue(1, EARLIER, rendered(payload(starts_at=f'{EARLIER:%Y-%m-%dT%H:%M:%SZ}', extra=named)))
    held.issues[issue.number] = issue
    elsewhere = f'/v1/webhook?{urllib.parse.urlencode({"owner": "another-owner", "repo": "another-repo"})}'

    status, _ = post(posting, payload(extra=named), path=elsewhere)

    assert status == 200
    assert len(issue.comments) == 1


# -- What is never commented -----------------------------------------------------------


@dataclass(frozen=True)
class Uncommented:
    """A post the commenter relays and comments nothing for, and whether it asks GitHub anything."""

    post: dict[str, Any]
    #: Whether the alert's issue was opened at an earlier firing, rather than by this post.
    opened_earlier: bool
    #: Whether GitHub's search shows the issue.
    searchable: bool
    #: Whether the commenter asks GitHub anything.
    asks: bool


UNCOMMENTED = {
    'the first firing': Uncommented(payload(), opened_earlier=False, searchable=True, asks=True),
    'a first firing the search does not show yet': Uncommented(
        payload(), opened_earlier=False, searchable=False, asks=True
    ),
    'a resolve': Uncommented(payload(status='resolved'), opened_earlier=True, searchable=True, asks=False),
    'a check-in': Uncommented(
        payload(tier='heartbeat', alertname='IssueLegCheckIn'), opened_earlier=True, searchable=True, asks=False
    ),
}


@pytest.mark.parametrize('case', UNCOMMENTED.values(), ids=UNCOMMENTED.keys())
def test_a_post_that_is_no_recurrence_is_relayed_and_commented_nothing(
    case: Uncommented, posting: str, receiver: tuple[Receiver, str], github: tuple[GitHub, str]
) -> None:
    """The first firing's issue is its notification; a resolve and a check-in are relayed and nothing more.

    A resolve and a check-in reach GitHub through the receiver alone: the
    commenter asks it nothing of them.
    """
    held, _ = github
    held.searchable = case.searchable
    if case.opened_earlier:
        _ = _opened_earlier(held)

    status, _ = post(posting, case.post)

    assert status == 200
    assert len(receiver[0].posts) == 1
    assert held.issues
    assert [issue.comments for issue in held.issues.values()] == [[] for _ in held.issues]
    assert bool(held.requests) == case.asks, held.requests


# -- Failures --------------------------------------------------------------------------


@pytest.mark.parametrize('status', [400, 500])
def test_a_post_the_receiver_fails_is_answered_as_it_came_and_commented_nothing(
    status: int, posting: str, receiver: tuple[Receiver, str], github: tuple[GitHub, str]
) -> None:
    """The receiver's answer reaches alertmanager unchanged, which decides whether to send the post again."""
    held, _ = github
    _ = _opened_earlier(held)
    receiver[0].status = status

    answered, body = post(posting, payload())

    assert (answered, json.loads(body)) == (status, {'error': f'the receiver answers {status}'})
    assert held.requests == []


def test_a_receiver_out_of_reach_is_answered_502_and_commented_nothing(
    app_key: rsa.RSAPrivateKey, github: tuple[GitHub, str], direct: None
) -> None:
    """A failure alertmanager sends again: a server error, which the receiver never gave."""
    del direct
    with socket.socket() as unused:
        unused.bind(('127.0.0.1', 0))
        closed = f'http://127.0.0.1:{unused.getsockname()[1]}'
    with _serving(_commenter(app_key, closed, github[1])) as address:
        status, _ = post(address, payload())

    assert status == 502
    assert github[0].requests == []


def test_a_comment_github_refuses_answers_500_and_the_post_sent_again_comments(
    posting: str, receiver: tuple[Receiver, str], github: tuple[GitHub, str]
) -> None:
    """A failure at GitHub is a failed notification, and alertmanager's next attempt comments once."""
    held, _ = github
    issue = _opened_earlier(held)
    held.refuses_comments = True

    status, _ = post(posting, payload())

    assert status == 500
    assert len(receiver[0].posts) == 1
    assert issue.comments == []

    held.refuses_comments = False
    status, _ = post(posting, payload())

    assert status == 200
    assert len(issue.comments) == 1


def test_an_issue_that_holds_no_marker_of_the_firing_answers_500(
    posting: str, receiver: tuple[Receiver, str], github: tuple[GitHub, str]
) -> None:
    """The search returned an issue the receiver did not write: nothing is commented, and alertmanager reads it again."""
    held, _ = github
    issue = _opened_earlier(held)
    receiver[0].writes = False

    status, _ = post(posting, payload())

    assert status == 500
    assert issue.comments == []


# -- The program -----------------------------------------------------------------------


def test_the_program_told_to_stop_answers_the_post_in_hand_and_exits_0(
    app_key: rsa.RSAPrivateKey, receiver: tuple[Receiver, str], github: tuple[GitHub, str]
) -> None:
    """SIGTERM arriving while a recurrence is relayed: the post is still commented and answered, and the program ends."""
    held, _ = github
    issue = _opened_earlier(held)
    command = [sys.executable, '-I', '-B', commenter.__file__, *_arguments(receiver[1], github[1])]
    # The environment is the key alone, so no proxy stands between the program and the stand-ins.
    with process_sessions.started(
        command, env={KEY_VARIABLE: _pem(app_key)}, stderr=process_sessions.PIPE, text=True
    ) as program:
        log = program.stderr
        assert log is not None
        serving = next((found for line in log if (found := re.search(r'on port (\d+)', line))), None)
        assert serving, 'the program ended before it served'
        receiver[0].relayed = lambda: os.kill(program.pid, signal.SIGTERM)

        status, _ = post(f'http://127.0.0.1:{serving[1]}', payload())

        assert status == 200
        assert len(issue.comments) == 1
        assert program.wait(timeout=COMMAND_TIMEOUT) == 0, log.read()


def test_the_program_imports_nothing_the_image_does_not_carry() -> None:
    """The `github-sdk` image holds the interpreter and PyGithub alone, and no code of this repository."""
    tree = ast.parse(Path(commenter.__file__).read_text())
    imported = {
        name.split('.')[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''])
    }

    assert imported - {'github'} <= set(sys.stdlib_module_names) | {'__future__'}
