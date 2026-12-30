"""The transport, and what an instance is before it is sent the login.

**The transport.** Every request goes to `<endpoint>/control/<path>`, and a
credentialed one carries the login as HTTP basic authentication, which the
instance accepts on every `/control/` path. The login goes out as UTF-8,
because that is how the instance stored it: `configure` took it as JSON, while
`requests` writes a `str` login in Latin-1, which no account made from a
non-ASCII login matches. A request the instance refuses raises, naming the
method, the path, the status and the instance's own reason, which it writes as
the body of every refusal: a refusal is never read as an empty answer. **A
redirect is a refusal too**, naming where it points, and is never followed: an
instance in first run answers every path but its install routes with `302` to an
`install.html` beside the path, and following those ends in `TooManyRedirects`
thirty round trips later, saying nothing about why.

**A body goes out as JSON whose whole numbers are integers.** A property bag
reaches a dynamic provider with every number a float, and the instance decodes
its integer fields with Go's `encoding/json`, which refuses `24.0` for a
`uint32`. So `wire` writes a float that holds a whole number as an integer.

**The classification** says what an instance is before anything sends it the
login, from at most three requests:

1.  `GET <endpoint>/control/status` with no credentials, which the instance's
    login limiter never counts. `401` means an account exists: step 3. `200`
    means the instance holds no account. A refused or timed-out connection
    goes to step 2. Any other answer is unusable, and named.
2.  `GET <setup_endpoint>/control/install/get_addresses` with no credentials.
    `200` means **first run**: the instance started with no configuration
    file, answers no DNS, and serves only its setup wizard, there. A refused
    or timed-out connection here as well means the instance is unreachable.
3.  `GET <endpoint>/control/status` with the login. `200` means
    **configured**; `401` means the login is refused.

The API's port is asked first, so a configured instance never sees a request on
the setup port, and a caller that reaches the API's port alone waits on the
other only when the API is down. Every other verdict raises, and so does a
request that fails some other way -- an answer broken off after the login went
out -- so the login is never sent a second time.

**A refused login costs one failed login per instance per command**, against
an instance that blocks the caller's address for fifteen minutes after five.
Each operation that dials an instance classifies it once, and one resource
configures an instance (`configuration`), so a command's first refusal on an
instance fails that resource's step and the command. Planning sends no login,
since `check` and `diff` call no instance. The login a step carries is not
always the configured one: the `pulumi-python` provider records the stack's
configuration in state at every update, failed ones included, and a refresh is
served with the recorded one (framework/pulumi.md §5.3 E13). So a refreshing
command sends the recorded login in its refreshes and the current one only in
its update, which runs only if those refreshes were accepted; and after a
wrong login has been recorded, a refreshing command keeps sending it whatever
the configuration now says, until a plain `pulumi up` records the current one.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

import requests
from requests.auth import HTTPBasicAuth

__all__ = (
    'DOWNLOAD_TIMEOUT',
    'TIMEOUT',
    'UNANSWERED',
    'Api',
    'Get',
    'Verdict',
    'classify',
    'described',
    'raise_refused',
    'wire',
)

#: Long enough for a busy resolver, short enough that an unreachable UDM fails
#: the resource instead of hanging the stack.
TIMEOUT = 15

#: For a request that makes the instance download a filter list before it
#: answers. The instance bounds its own download by its HTTP client's timeout,
#: which is its server's five-minute write timeout (`home/httpclient.go`,
#: `home/web.go` `writeTimeout`), so the request is given that and a margin.
DOWNLOAD_TIMEOUT = 330


#: A section module's read of one path under `/control/`: the instance's answer, decoded.
type Get = Callable[[str], Any]


class Verdict(enum.Enum):
    """What an instance is, where it can be configured at all."""

    #: It holds an account, and the login is it.
    CONFIGURED = 'configured'
    #: It started with no configuration file and serves only its setup wizard.
    FIRST_RUN = 'first run'


def wire(value: Any) -> Any:
    """`value` with every float that holds a whole number written as an integer, at any depth."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, Mapping):
        return {key: wire(item) for key, item in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, Sequence) and not isinstance(value, str):
        return [wire(item) for item in value]  # pyright: ignore[reportUnknownVariableType]
    return value


def described(response: requests.Response) -> str:
    """A response as a message names it: the status, where a redirect points, and the instance's reason.

    The reason is relayed whole because no answer repeats the login, the one
    secret an instance is sent: the setup handler writes the password into
    none of its refusals (v0.107.79: `home/controlinstall.go`).
    """
    where = f' to {response.headers.get("Location")}' if 300 <= response.status_code < 400 else ''
    reason = response.text.strip()
    return f'{response.status_code}{where}' + (f': {reason}' if reason else '')


class Api:
    """One session onto one instance, with the login or with no credentials at all."""

    def __init__(self, endpoint: str, username: str | None = None, password: str | None = None) -> None:
        self.base: str = endpoint.rstrip('/')
        self.session: requests.Session = requests.Session()
        if username is not None and password is not None:
            self.session.auth = HTTPBasicAuth(username.encode(), password.encode())

    def answer(
        self, method: Literal['GET', 'POST', 'PUT'], path: str, body: object = None, *, timeout: int = TIMEOUT
    ) -> requests.Response:
        """The instance's response, whatever its status. A redirect is returned, not followed."""
        url = self._url(path)
        match method:
            case 'GET':
                return self.session.get(url, timeout=timeout, allow_redirects=False)
            case 'POST':
                return self.session.post(url, json=wire(body), timeout=timeout, allow_redirects=False)
            case 'PUT':
                return self.session.put(url, json=wire(body), timeout=timeout, allow_redirects=False)

    def get(self, path: str) -> Any:
        """The instance's answer to a GET, decoded."""
        response = self.answer('GET', path)
        raise_refused(response, 'GET', path)
        return response.json()

    def post(self, path: str, body: object, *, timeout: int = TIMEOUT) -> None:
        raise_refused(self.answer('POST', path, body, timeout=timeout), 'POST', path)

    def put(self, path: str, body: object) -> None:
        raise_refused(self.answer('PUT', path, body), 'PUT', path)

    def _url(self, path: str) -> str:
        return f'{self.base}/control/{path}'


def raise_refused(response: requests.Response, method: str, path: str) -> None:
    """Raise unless the instance took the request."""
    if response.status_code >= 300:
        raise RuntimeError(f'{method} /control/{path} answered {described(response)}')


#: A connection that never produced an answer: refused, reset, or timed out.
UNANSWERED = (requests.ConnectionError, requests.Timeout)


def classify(endpoint: str, setup_endpoint: str, username: str, password: str) -> Verdict:
    """What the instance at `endpoint` is to this login; raises where it is neither configured nor in first run."""
    try:
        return _classified(endpoint.rstrip('/'), setup_endpoint.rstrip('/'), username, password)
    except requests.RequestException as broken:
        raise RuntimeError(f'classifying {endpoint} failed: {type(broken).__name__}: {broken}') from broken


def _classified(endpoint: str, setup_endpoint: str, username: str, password: str) -> Verdict:
    try:
        anonymous = Api(endpoint).answer('GET', 'status')
    except UNANSWERED as down:
        return _first_run_or_down(endpoint, setup_endpoint, down)
    if anonymous.status_code == 200:
        raise RuntimeError(
            f'{endpoint} answers without a login: the instance holds no account, so anyone who reaches it can '
            'configure it. Only the first-run setup makes an account; reset the instance (move its '
            'AdGuardHome.yaml aside and restart its machine) and run again with --refresh.'
        )
    if anonymous.status_code != 401:
        raise RuntimeError(
            f'GET {endpoint}/control/status answered {described(anonymous)}, which is neither an instance with an '
            'account (401) nor one without (200)'
        )
    try:
        answered = Api(endpoint, username, password).answer('GET', 'status')
    except UNANSWERED as down:
        raise RuntimeError(f'{endpoint} stopped answering while it was being classified: {down}') from down
    if answered.status_code == 200:
        return Verdict.CONFIGURED
    if answered.status_code == 401:
        raise RuntimeError(
            f'{endpoint} refused the login in adguardUsername and adguardPassword (401). Either it is not the '
            "instance's account, or the instance has blocked this address for 15 minutes after five refused "
            'logins; the answer does not tell the two apart. A run sends the login once per instance, so five '
            'runs within 15 minutes block the address too. A refresh sends the login the last pulumi up '
            'recorded, so once the configuration is right a plain pulumi up comes first. No endpoint changes an '
            'account: a rotated or lost login takes a reset of the instance (move its AdGuardHome.yaml aside and '
            'restart its machine).'
        )
    raise RuntimeError(f'GET {endpoint}/control/status with the login answered {described(answered)}')


def _first_run_or_down(endpoint: str, setup_endpoint: str, down: Exception) -> Verdict:
    try:
        wizard = Api(setup_endpoint).answer('GET', 'install/get_addresses')
    except UNANSWERED as also:
        raise RuntimeError(
            f'the instance is unreachable: {endpoint} ({down}) and its setup at {setup_endpoint} ({also})'
        ) from also
    if wizard.status_code == 200:
        return Verdict.FIRST_RUN
    raise RuntimeError(
        f'{endpoint} is unreachable ({down}), and {setup_endpoint}/control/install/get_addresses answered '
        f'{described(wizard)}, which is not an instance in first run'
    )
