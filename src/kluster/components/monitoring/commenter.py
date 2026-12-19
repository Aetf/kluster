"""The commenter: it relays alertmanager's posts to the issue receiver, and comments once on the issue of each recurrence.

**A program of its own.** The monitoring component renders this file into a
ConfigMap (`components.monitoring.issues`), and the `github-sdk` image runs it
with the interpreter and PyGithub it carries (framework/ci.md §4), as a
container of the issue receiver's pod. So it imports nothing of `kluster` and
nothing beside the standard library and PyGithub: the image holds nothing
else, and a test holds the imports to that.

**What a post comes to.** alertmanager posts to the commenter's port, which
the receiver's Service reaches. For each post, in order:

1.  The post is relayed to the receiver unchanged, with its path and its
    query, and its answer awaited. An answer other than a success is
    answered as it came, and nothing is commented; a receiver out of reach,
    one that refuses the connection or does not answer within
    `RELAY_TIMEOUT`, is answered `502`. Either way alertmanager counts a
    failed notification.
2.  A post that cannot be a recurrence is answered with the receiver's
    success: one that is not `firing`, one that does not carry exactly one
    alert, and one whose alert carries a label `--except-label` names.
3.  The issue the receiver has just written is found by the receiver's own
    search and rule: the newest issue whose text holds `alert_id` of the
    post's group labels, in the repository the receiver writes to, which the
    post's query names and the post's common labels `OWNER_LABEL` and
    `REPO_LABEL` override. None found is a first firing, whose new issue
    GitHub's search does not show yet, and is answered with the receiver's
    success.
4.  The issue is read by its number, and commented where every gate holds:
    its body holds `firing_marker` of the alert's start, and an issue whose
    body holds none answers `500`, since it is not the issue the receiver
    wrote; the issue was created before the firing started, since one
    created at or after it was opened for this firing and its creation
    mail is the notification; and no comment of it holds the marker, which
    would mean this firing is commented. The comment is `head` of the body.
5.  Any failure at GitHub answers `500`, and alertmanager sends the post
    again: the receiver rewrites the issue to the text it holds, and the
    marker keeps the comment from being posted twice.

The order is the point: GitHub mails a comment under the title the issue has
when it lands, which the receiver's write has just set. One line per post
logs what came of it, naming the alert, its start and the issue.

**The key of a firing is its start.** A firing is its alert's `startsAt`, to
the second, in UTC, which the issue's body template renders as a hidden line
after the playbook (`firing_marker`); a repeat of one firing carries the same
start. The comment is the body up to and including that line, so it carries
the summary, the reading, the start and the playbook, and ends before the
receiver's hash line, the hidden line holding the hash.

**Posts are served one at a time**, so a check never races the comment of
another post, and a client that stays silent for `READ_TIMEOUT` while its
post is read is dropped, so one stalled connection holds the posts queued
behind it that long and no longer. A post costs a search, a read of the
issue and its comments, and a comment at most; PyGithub's own pacing between
requests and its retries are off, so a post answers as soon as GitHub does
and a failure reaches alertmanager, which sends the post again.

**On SIGTERM it finishes the post in hand, stops serving and exits 0**, so a
post whose issue the receiver has written is commented and answered, rather
than sent again. A post still in the relay is answered `502` if the receiver,
which the same signal stops, goes without answering it. A connection not yet
taken up, or one cut where the post outlasts the pod's grace period, carries
no answer. alertmanager sends each of these again: it retries a `5xx` and a
connection that fails (`Notify` in `notify/webhook/webhook.go` and `Check` in
`notify/util.go`, at v0.32.1) until the attempt's bound, its route's group
interval (the comment on `READ_TIMEOUT`), and a group whose attempt failed is
sent again at its next interval.

**It authenticates as the App's installation**, by the App's id and the
installation's, which it is given as arguments, and the App's key, read
from the environment variable `--key-variable` names. PyGithub mints the
one-hour installation token from the key and mints another before it
expires.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import signal
import socket
import socketserver
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from typing import Any

from github import Auth, Github

__all__ = (
    'OWNER_LABEL',
    'READ_TIMEOUT',
    'RELAY_TIMEOUT',
    'REPO_LABEL',
    'Answer',
    'Commenter',
    'NotThisFiring',
    'Post',
    'alert_id',
    'firing_marker',
    'head',
    'main',
    'server',
)

log = logging.getLogger('commenter')

#: How long a relay waits for the receiver's answer, which makes a search and
#: a write or two at GitHub.
RELAY_TIMEOUT = 60

#: How long a connection may stay silent while its post is read before it is
#: dropped, in seconds. alertmanager writes a post whole as soon as it
#: connects, so a live connection is read at once, and a silent one holds
#: every post queued behind it. alertmanager gives each attempt at a post its
#: route's group interval and no less than ten seconds, and the webhook sets
#: no timeout of its own (alertmanager's `dispatch/dispatch.go`, and
#: `timeoutFunc` in `cmd/alertmanager/main.go`, at v0.28.1); the shortest
#: group interval of a route to the issue receiver is the issue leg's
#: check-in's, a minute (`HEARTBEAT_GROUP_INTERVAL`). The bound is a sixth of
#: that, which leaves a post queued behind a stalled connection most of its
#: attempt.
READ_TIMEOUT = 10

#: The common labels of a post that name the repository its issue is in over
#: the post's query, as the receiver reads them (`resolveRepository` in
#: `pkg/notifier/github.go` at alertmanager-to-github v0.3.2).
OWNER_LABEL = 'atg_owner'
REPO_LABEL = 'atg_repo'

#: The characters Go's `encoding/json` writes escaped beyond JSON's own, and
#: how: HTML's `<`, `>` and `&`, and the two line terminators JavaScript reads
#: as line breaks.
_GO_ESCAPES = {
    '<': '\\u003c',
    '>': '\\u003e',
    '&': '\\u0026',
    '\N{LINE SEPARATOR}': '\\u2028',
    '\N{PARAGRAPH SEPARATOR}': '\\u2029',
}


def alert_id(labels: Mapping[str, str]) -> str:
    """The hash the receiver writes into an alert's issue: the SHA-256, in hex, of its id template's rendering of `labels`.

    The template is `{{ json .Payload.GroupLabels }}`, which renders the map
    as Go's `encoding/json` writes it: keys in byte order, no space, and
    `<`, `>`, `&`, U+2028 and U+2029 escaped where JSON itself leaves them.
    """
    text = json.dumps(dict(labels), ensure_ascii=False, separators=(',', ':'), sort_keys=True)
    for character, escaped in _GO_ESCAPES.items():
        text = text.replace(character, escaped)
    return hashlib.sha256(text.encode()).hexdigest()


def firing_marker(starts_at: dt.datetime) -> str:
    """The line the issue's body renders for a firing that started at `starts_at`: the start in UTC, to the second, hidden."""
    return f'<!-- firing {starts_at.astimezone(dt.UTC):%Y-%m-%dT%H:%M:%SZ} -->'


def head(body: str, marker: str) -> str | None:
    """`body` up to and including `marker`, or `None` where `body` does not hold it."""
    at = body.find(marker)
    return None if at < 0 else body[: at + len(marker)]


@dataclass(frozen=True)
class Post:
    """What a post of one alert says that decides its comment: its status, its labels, its group's and common labels, and its start."""

    status: str
    labels: Mapping[str, str]
    group_labels: Mapping[str, str]
    common_labels: Mapping[str, str]
    starts_at: dt.datetime

    @property
    def name(self) -> str:
        """The alert's name, for the log."""
        return self.labels.get('alertname', '?')

    @classmethod
    def read(cls, body: bytes) -> Post | None:
        """The post alertmanager's webhook body carries, or `None` where it carries other than one alert."""
        payload: dict[str, Any] = json.loads(body)
        alerts: list[dict[str, Any]] = payload.get('alerts') or []
        if len(alerts) != 1:
            return None
        (alert,) = alerts
        return cls(
            status=str(payload.get('status')),
            labels=dict(alert.get('labels') or {}),
            group_labels=dict(payload.get('groupLabels') or {}),
            common_labels=dict(payload.get('commonLabels') or {}),
            starts_at=dt.datetime.fromisoformat(alert['startsAt']),
        )


@dataclass(frozen=True)
class Answer:
    """An HTTP answer: its status, its content type and its body."""

    status: int
    content_type: str
    body: bytes

    @property
    def succeeded(self) -> bool:
        return 200 <= self.status < 300


class NotThisFiring(Exception):
    """The issue found for a firing holds no marker of it: the search returned an issue other than the one the receiver wrote."""


class Commenter:
    """The relay to the receiver at `receiver`, and the comment on a recurrence through `github`.

    A post whose alert carries any label of `excepted` is relayed and never
    commented.
    """

    def __init__(self, github: Github, *, receiver: str, excepted: Mapping[str, str]) -> None:
        self.github: Github = github
        self.receiver: str = receiver.rstrip('/')
        self.excepted: Mapping[str, str] = excepted

    def relay(self, path: str, body: bytes, content_type: str) -> Answer:
        """The receiver's answer to `body` posted at `path`, its query included.

        `OSError` where the receiver is out of reach: it refuses the
        connection, or does not answer within `RELAY_TIMEOUT`.
        """
        request = urllib.request.Request(
            f'{self.receiver}{path}', data=body, headers={'Content-Type': content_type}, method='POST'
        )
        try:
            with urllib.request.urlopen(request, timeout=RELAY_TIMEOUT) as response:
                return Answer(response.status, response.headers.get('Content-Type', ''), response.read())
        except urllib.error.HTTPError as error:
            with error:
                return Answer(error.code, error.headers.get('Content-Type', ''), error.read())

    def comment(self, path: str, post: Post) -> str:
        """Comments on `post`'s issue where it is a recurrence not yet commented, and says what came of it.

        `NotThisFiring` where the issue's body holds no marker of the post's
        start; PyGithub's exceptions where GitHub answers an error, and its
        HTTP client's where GitHub is out of reach.
        """
        if post.status != 'firing':
            return f'{post.status}: nothing to comment'
        if any(post.labels.get(name) == value for name, value in self.excepted.items()):
            return 'a post that is never commented, by its labels'
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
        owner = post.common_labels.get(OWNER_LABEL) or query['owner'][0]
        repo = post.common_labels.get(REPO_LABEL) or query['repo'][0]
        repository = f'{owner}/{repo}'
        found = self.github.search_issues(
            f'repo:{repository} is:issue "{alert_id(post.group_labels)}"', sort='created', order='desc'
        ).get_page(0)
        if not found:
            return 'no issue holds the alert yet: a first firing, which the new issue notifies'
        newest = max(found, key=lambda it: it.created_at)
        issue = self.github.get_repo(repository).get_issue(newest.number)
        marker = firing_marker(post.starts_at)
        text = head(issue.body or '', marker)
        if text is None:
            raise NotThisFiring(f'issue #{issue.number} holds no marker of this firing, {marker}')
        if issue.created_at >= post.starts_at.replace(microsecond=0):
            return f'issue #{issue.number} was opened for this firing, which its creation notifies'
        if any(marker in (it.body or '') for it in issue.get_comments()):
            return f'issue #{issue.number} is already commented for this firing'
        _ = issue.create_comment(text)
        return f'issue #{issue.number}: commented'


def _handler(commenter: Commenter) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        # Every read and write of the connection; `handle_one_request` drops
        # a connection whose read outlasts it.
        timeout = READ_TIMEOUT

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            try:
                answer = commenter.relay(self.path, body, self.headers.get('Content-Type') or 'application/json')
            except OSError as error:
                log.warning('the receiver is out of reach, nothing commented: %s', error)
                self._answer(Answer(502, 'text/plain', f'the receiver is out of reach: {error}'.encode()))
                return
            if not answer.succeeded:
                log.warning(
                    'the receiver answered %s, nothing commented: %s',
                    answer.status,
                    answer.body.decode(errors='replace').strip(),
                )
                self._answer(answer)
                return
            try:
                post = Post.read(body)
                if post is None:
                    log.info('a post of other than one alert: nothing to comment')
                else:
                    outcome = commenter.comment(self.path, post)
                    log.info('%s, started %s: %s', post.name, f'{post.starts_at.astimezone(dt.UTC):%FT%TZ}', outcome)
            except Exception as error:
                # Whatever stopped the comment, the post is answered 500, so
                # alertmanager sends it again; the log names what failed.
                log.exception('the receiver succeeded, and the comment failed')
                self._answer(Answer(500, 'text/plain', f'the comment failed: {error}'.encode()))
                return
            self._answer(answer)

        def _answer(self, answer: Answer) -> None:
            self.send_response(answer.status)
            self.send_header('Content-Type', answer.content_type)
            self.send_header('Content-Length', str(len(answer.body)))
            self.end_headers()
            self.wfile.write(answer.body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's parameter name
            del format, args

        def log_error(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's parameter name
            log.warning('a connection from %s: %s', self.client_address[0], format % args)

    return Handler


class _Server(socketserver.TCPServer):
    """A server of one request at a time, on every address of both families where the host has IPv6, and on IPv4's otherwise."""

    allow_reuse_address = True
    address_family = socket.AF_INET6 if socket.has_dualstack_ipv6() else socket.AF_INET

    def server_bind(self) -> None:
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def server(arguments: Sequence[str], environ: Mapping[str, str]) -> socketserver.TCPServer:
    """The commenter, bound to its port and ready to serve, from its command line and the environment holding the key."""
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument('--port', type=int, required=True, help='the port posts arrive on')
    _ = parser.add_argument('--receiver', required=True, help="the receiver's address, which posts are relayed to")
    _ = parser.add_argument('--github-app-id', type=int, required=True)
    _ = parser.add_argument('--github-app-installation-id', type=int, required=True)
    _ = parser.add_argument('--key-variable', required=True, help="the variable holding the App's private key")
    _ = parser.add_argument('--github-api', default='https://api.github.com', help="GitHub's API")
    _ = parser.add_argument(
        '--except-label',
        action='append',
        default=[],
        metavar='NAME=VALUE',
        help='a label whose alert is relayed and never commented',
    )
    parsed = parser.parse_args(arguments)
    excepted = dict(item.split('=', 1) for item in parsed.except_label)
    auth = Auth.AppInstallationAuth(
        Auth.AppAuth(parsed.github_app_id, environ[parsed.key_variable]), parsed.github_app_installation_id
    )
    github = Github(
        auth=auth,
        base_url=parsed.github_api,
        retry=None,
        seconds_between_requests=None,
        seconds_between_writes=None,
        lazy=True,
    )
    commenter = Commenter(github, receiver=parsed.receiver, excepted=excepted)
    host = '::' if _Server.address_family == socket.AF_INET6 else '0.0.0.0'
    return _Server((host, parsed.port), _handler(commenter))


def main(arguments: Sequence[str] | None = None) -> int:
    """Serves posts until SIGTERM, and returns once the post in hand is answered."""
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s', stream=sys.stderr)
    with server(sys.argv[1:] if arguments is None else arguments, os.environ) as serving:
        # The kernel drops a signal process 1 has no handler for. `shutdown`
        # waits for `serve_forever` to return, which the handler interrupts,
        # so it is called from a thread; the post in hand is finished first.
        _ = signal.signal(signal.SIGTERM, lambda _signum, _frame: threading.Thread(target=serving.shutdown).start())
        log.info('relaying posts on port %s', serving.server_address[1])
        serving.serve_forever()
    log.info('stopped by SIGTERM')
    return 0


if __name__ == '__main__':
    sys.exit(main())
