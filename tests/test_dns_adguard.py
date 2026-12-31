"""The AdGuard provider, against a stand-in for one AdGuard Home v1.0.3 instance.

**A provider under test is configured first**, because a provider in production
is: the plugin deserializes it out of a resource's `__provider` property and
calls `configure` before handing it any operation (framework/pulumi.md §5.3
E2). `configured_provider` below does that with a `ConfigureRequest` built the
way the plugin builds one -- the same class, the same project namespace -- so
what the tests exercise is the real ordering rather than attributes set by
hand.

**The stand-in is a model of the release, and it only tightens** (testing.md
§4). `Instance` serves every endpoint the provider reaches, on the port the
release serves it on, starts from what a fresh v1.0.3 serves once its
first-run setup has configured it, and keeps what the release does that a
careless caller would miss. `Network` routes a request to an instance by host,
and a port nothing listens on refuses the connection:

1.  `set_rules` replaces the list whole, and answers a body that is not JSON
    with 415.
2.  `filtering/status`, `clients` and the access lists answer an empty list as
    `null`.
3.  `add_url` downloads first and refuses a list it cannot fetch, naming it, and
    an empty one (400). It refuses a URL present in either kind (400), and
    stores every list enabled.
4.  `remove_url` answers success for an absent URL, and `set_url` refuses one
    (400). `set_url` refuses to enable a list it cannot fetch (400), and does
    not say which list that is.
5.  `clients/update` rebuilds the client from the body: a `null` flag becomes
    false, and the stored UID is kept. `clients/add` refuses a clashing name or
    identifier, and `clients/delete` refuses an absent name. The instance
    reports identifiers grouped by kind, each kind sorted, and tags sorted.
6.  `dns_config` sets only the fields present, refuses an empty `upstream_mode`
    (400), and counts a restart for every request carrying a field it restarts
    on. `dns_info` answers `load_balance` for load balancing, and an instance
    on 0.107 answers `""` (`Instance.load_balancing`).
7.  A UI pause: `/control/protection` clears it, while `dns_config`'s
    `protection_enabled` leaves it, and `dns_info` reports `false` until it
    expires.
8.  A fresh instance holds v1.0.3's defaults, the two default lists among
    them.
9.  Every endpoint can refuse (401). A refused request changes nothing, and its
    body is plain text, never the payload.
10. A whole number written as a float -- `20.0` -- is refused (400) for every
    field the instance decodes as an integer.
11. **First run**: the API's port is closed and there is no DNS. On the setup
    port, `install/get_addresses` answers `200` and every other path `302`, to
    an `install.html` beside the path; followed, the redirects end in
    `TooManyRedirects`.
12. `install/configure`'s refusals -- a body that does not parse, a port 0, an
    unknown language, an address the box does not hold, a password under eight
    characters -- each leave first run. A success moves the API to the web
    address, creates the one account and closes the setup port.
13. The install routes answer `403` on the API's port after `configure`, and
    `404` after a restart, before any login is asked for.
14. A `configure` that answered `500` leaves the setup port up, and refuses
    later calls with `400` until a restart, which is a clean first run.
15. **No account**: every path answers without credentials. **The limiter**:
    a request without credentials is not counted, an accepted login resets the
    count, and after five refused logins the right one is refused (401) too,
    until a restart.
16. `access/set` refuses a list that names one entry twice (400), in whatever
    case each is written.

A case catches an operation that reads a refusal as success by expecting the
operation to raise; what the instance holds afterwards is the stand-in's doing,
not the provider's.

**The first-run setup's rebind wait runs on a clock its own sleeps advance**
(`unhurried`, testing.md §7 item 5), so its deadline and its interval are the
module's own and a case spends no wall time on them.
"""

from __future__ import annotations

import base64
import copy
import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, NamedTuple, cast
from urllib.parse import urlsplit

import pulumi.dynamic as dynamic
import pytest
import requests
from mock_monitor import Recorder, declaring, run_with
from pulumi.runtime import rpc
from requests.auth import AuthBase, HTTPBasicAuth
from serialized_provider import serialized

from kluster.providers import adguard, configured
from kluster.providers.adguard import api, configuration

INSTANCE = 'adguard-alice'
#: The ports an instance serves its API and its setup wizard on.
API_PORT = 80
SETUP_PORT = 3000
ENDPOINT = 'http://10.0.5.3:80'
SETUP_ENDPOINT = 'http://10.0.5.3:3000'
MOVED = 'http://10.0.5.30:80'
USERNAME = 'admin'
PASSWORD = 'a-typed-secret'
#: What a setup declares: the web server on every address on the API's port,
#: and DNS on every address.
LISTEN: dict[str, Any] = {'web': {'ip': '0.0.0.0', 'port': API_PORT}, 'dns': {'ip': '0.0.0.0', 'port': 53}}
#: Refused logins after which the instance refuses the right one too.
LIMIT = 5

#: The project the configuration keys below are namespaced by. An unqualified
#: key is resolved against the running project, which is how the plugin finds
#: it (framework/pulumi.md §5.3 E2).
PROJECT = 'kluster'

#: The status a refusing instance answers with: AdGuard Home's answer to a
#: `/control/` request whose login it does not accept. What a case asks is
#: that an error status is not read as success, so no case turns on which
#: error it is.
REFUSED = 401


# --------------------------------------------------------------------------
# The stand-in.

#: What a fresh v1.0.3 serves, from a throwaway instance configured through
#: its first-run setup and nothing else. Lists the instance computes or
#: measures are left out.
FRESH_DNS: dict[str, Any] = {
    'upstream_dns': ['https://cloudflare-dns.com/dns-query'],
    'upstream_dns_file': '',
    'bootstrap_dns': ['1.0.0.1', '1.1.1.1', '2606:4700:4700::1001', '2606:4700:4700::1111'],
    'fallback_dns': [],
    'protection_enabled': True,
    'ratelimit': 20,
    'ratelimit_subnet_len_ipv4': 24,
    'ratelimit_subnet_len_ipv6': 56,
    'upstream_timeout': 10,
    'ratelimit_whitelist': [],
    'blocking_mode': 'default',
    'edns_cs_enabled': False,
    'edns_cs_use_custom': False,
    'dnssec_enabled': True,
    'disable_ipv6': False,
    'upstream_mode': 'load_balance',
    'blocked_response_ttl': 10,
    'cache_size': 4194304,
    'cache_ttl_min': 0,
    'cache_ttl_max': 0,
    'cache_enabled': True,
    'cache_optimistic': False,
    'resolve_clients': True,
    'use_private_ptr_resolvers': True,
    'local_ptr_upstreams': [],
    'blocking_ipv4': '',
    'blocking_ipv6': '',
    'edns_cs_custom_ip': '',
}
DNS_FILTER = 'https://adguardteam.github.io/HostlistsRegistry/assets/filter_1.txt'
ADAWAY = 'https://adguardteam.github.io/HostlistsRegistry/assets/filter_2.txt'
LIST_ONE = 'https://lists.test/one.txt'
ALLOW = 'https://lists.test/allow.txt'
FRESH_FILTERS: list[dict[str, Any]] = [
    {'url': DNS_FILTER, 'name': 'AdGuard DNS filter', 'id': 1, 'rules_count': 179384, 'enabled': True},
    {'url': ADAWAY, 'name': 'AdAway Default Blocklist', 'id': 2, 'rules_count': 0, 'enabled': False},
]
FRESH_SAFE_SEARCH: dict[str, Any] = {
    'enabled': False,
    'bing': True,
    'duckduckgo': True,
    'ecosia': True,
    'google': True,
    'pixabay': True,
    'yandex': True,
    'youtube': True,
}
SCHEDULE: dict[str, Any] = {'time_zone': 'UTC'}

#: The fields `dns_config` restarts the DNS server for whenever they are present
#: (`dnsforward/http.go`, `setConfigRestartable`). `ratelimit` and
#: `upstream_timeout` restart it only when they change.
RESTARTS_IF_PRESENT = frozenset(
    {
        'upstream_dns',
        'local_ptr_upstreams',
        'upstream_dns_file',
        'bootstrap_dns',
        'fallback_dns',
        'edns_cs_enabled',
        'edns_cs_use_custom',
        'cache_enabled',
        'cache_size',
        'cache_ttl_min',
        'cache_ttl_max',
        'cache_optimistic',
        'resolve_clients',
        'use_private_ptr_resolvers',
        'ratelimit_subnet_len_ipv4',
        'ratelimit_subnet_len_ipv6',
        'ratelimit_whitelist',
    }
)

#: The fields each endpoint decodes as an integer, which Go's decoder refuses as
#: `20.0`.
INTEGERS: dict[str, frozenset[str]] = {
    'dns_config': frozenset(
        {
            'ratelimit',
            'ratelimit_subnet_len_ipv4',
            'ratelimit_subnet_len_ipv6',
            'upstream_timeout',
            'blocked_response_ttl',
            'cache_size',
            'cache_ttl_min',
            'cache_ttl_max',
        }
    ),
    'filtering/config': frozenset({'interval'}),
    'protection': frozenset({'duration'}),
    'clients/add': frozenset({'upstreams_cache_size'}),
}

#: The safe-search keys a client or the global setting carries.
SAFE_SEARCH_KEYS = tuple(FRESH_SAFE_SEARCH)

#: The client fields the instance rebuilds a client from (`clientJSON`), with
#: what it takes for a `null`.
CLIENT_FLAGS = ('ignore_querylog', 'ignore_statistics', 'upstreams_cache_enabled')

DAY = 24 * 60 * 60 * 1000

#: The instance's reason for a list whose server answers it `502`
#: (`filtering/filter.go`, `readFromHTTP`).
UNFETCHED = 'got status code 502, want 200'


class Refusal(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status: int = status
        self.reason: str = reason


class FakeResponse:
    def __init__(
        self, url: str, payload: object, status: int = 200, text: str = '', headers: dict[str, str] | None = None
    ) -> None:
        self.url: str = url
        self.payload: object = payload
        self.status_code: int = status
        self.text: str = text
        self.headers: dict[str, str] = headers or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f'{self.status_code} Client Error for url: {self.url}')

    def json(self) -> object:
        if self.status_code >= 400:
            # A refusal's body is empty or plain text, never the payload.
            raise requests.JSONDecodeError('Expecting value', '', 0)
        return self.payload


def _is_http(url: Any) -> bool:
    return isinstance(url, str) and re.fullmatch(r'https?://[^/\s]+(/\S*)?', url) is not None


def _sorted_ids(ids: list[str]) -> list[str]:
    """The identifiers as `client.Persistent` reports them (`client/persistent.go`, `SetIDs`, `Identifiers`)."""
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    subnets: list[ipaddress.IPv4Interface | ipaddress.IPv6Interface] = []
    macs: list[bytes] = []
    client_ids: list[str] = []
    for index, each in enumerate(ids):
        if not each:
            raise Refusal(400, f'setting id: at index {index}: id: empty value')
        try:
            addresses.append(ipaddress.ip_address(each))
            continue
        except ValueError:
            pass
        if '/' in each:
            subnets.append(ipaddress.ip_interface(each))
        elif re.fullmatch(r'([0-9a-f]{2}[:-]){5}[0-9a-f]{2}', each, re.IGNORECASE):
            macs.append(bytes.fromhex(re.sub('[:-]', '', each)))
        elif re.fullmatch(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?', each, re.IGNORECASE):
            client_ids.append(each.lower())
        else:
            raise Refusal(400, f'setting id: at index {index}: invalid clientid {each!r}')
    return [
        *(str(address) for address in sorted(addresses, key=lambda a: (a.version, int(a)))),
        *(str(subnet) for subnet in sorted(subnets, key=lambda s: (-s.network.prefixlen, s.version, int(s.ip)))),
        *(':'.join(f'{octet:02x}' for octet in mac) for mac in sorted(macs)),
        *sorted(client_ids),
    ]


class Call(NamedTuple):
    """One connection attempt, answered or not."""

    method: str
    port: int
    #: The path under `/control/`.
    path: str
    #: The basic-authentication pair it carried, read as UTF-8, or `None` for none.
    auth: tuple[str, str] | None


@dataclass
class Instance:
    """One AdGuard instance: its listeners, its accounts, its configuration, and a log of what was asked of it."""

    #: The rewrite list's rows, in the order the instance holds them.
    entries: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    #: Every POST, as `(last path segment, body)`, refused ones included.
    posts: list[tuple[str, Any]] = field(default_factory=list[tuple[str, Any]])
    #: Every request a listener took, as `(method, path under /control/, body)`, refused ones included.
    requests: list[tuple[str, str, Any]] = field(default_factory=list[tuple[str, str, Any]])
    #: Every connection attempt, a refused or timed-out one included.
    calls: list[Call] = field(default_factory=list[Call])
    #: Every session that dialed it, so a test can ask whether anything did.
    opened: list[FakeSession] = field(default_factory=list['FakeSession'])
    #: The paths under `/control/` the instance refuses. A refused request
    #: changes nothing the instance holds.
    refusing: set[str] = field(default_factory=set[str])

    #: The accounts, as `(name, password)`. Empty is an instance configured
    #: with `users: []`, which asks no request for a login (item 15).
    accounts: list[tuple[str, str]] = field(default_factory=lambda: [(USERNAME, PASSWORD)])
    #: Where the configuration's web server listens, as `(address, port)`, or
    #: `None` while there is no configuration file: in first run, and after a
    #: `configure` that failed to write it.
    web: tuple[str, int] | None = ('0.0.0.0', API_PORT)
    #: The setup wizard's port, on every address, or `None` while it is down.
    wizard: int | None = None
    #: Whether this process left first run through `configure` (item 13).
    installed_here: bool = False
    #: Whether a `configure` failed after adding the account (item 14).
    half_applied: bool = False
    #: Whether the work directory takes the file `configure` writes.
    writable: bool = True
    #: The addresses the box holds, which `configure` can bind.
    addresses: frozenset[str] = frozenset({'10.0.5.3', '10.0.5.30', '10.0.5.4', '127.0.0.1'})
    #: Refused logins since the last accepted one (item 15).
    failures: int = 0
    #: Ports whose packets are dropped, so a connection times out rather than being refused.
    dropped: set[int] = field(default_factory=set[int])
    #: Connections to the web server refused after `configure`, before it has rebound.
    rebinding: int = 0

    user_rules: list[str] | None = None
    #: The rewrite list's switch, which `configure` leaves on.
    rewrites_enabled: bool = True
    filtering_enabled: bool = True
    interval: int = 24
    filters: list[dict[str, Any]] = field(default_factory=lambda: copy.deepcopy(FRESH_FILTERS))
    whitelist_filters: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    #: The lists the instance can download, by URL, with how many rules each
    #: holds. Any other URL answers it `502`.
    fetchable: dict[str, int] = field(
        default_factory=lambda: {DNS_FILTER: 179384, ADAWAY: 6540, LIST_ONE: 10, ALLOW: 2}
    )
    safebrowsing: bool = False
    parental: bool = False
    safe_search: dict[str, Any] = field(default_factory=lambda: dict(FRESH_SAFE_SEARCH))
    blocked_services: dict[str, Any] = field(default_factory=lambda: {'ids': [], 'schedule': dict(SCHEDULE)})
    dns: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(FRESH_DNS))
    #: A pause the UI set: protection reads as off until it expires.
    paused: bool = False
    #: What `dns_info` answers for load balancing: `""` on 0.107 (item 6).
    load_balancing: str = 'load_balance'
    #: How many times a `dns_config` request restarted the DNS server.
    restarts: int = 0
    access: dict[str, Any] = field(
        default_factory=lambda: {
            'allowed_clients': None,
            'disallowed_clients': None,
            'blocked_hosts': ['version.bind', 'id.server', 'hostname.bind'],
        }
    )
    #: The persistent clients, each as the API reports it plus its stored `uid`.
    clients: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    auto_clients: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {'whois_info': {}, 'ip': '192.168.80.1', 'name': '', 'source': 'ARP'},
            {'whois_info': {'country': 'AU', 'orgname': 'Example'}, 'ip': '203.0.113.9', 'name': '', 'source': 'WHOIS'},
        ]
    )
    querylog: dict[str, Any] = field(
        default_factory=lambda: {
            'ignored': [],
            'interval': 90 * DAY,
            'enabled': True,
            'ignored_enabled': False,
            'anonymize_client_ip': False,
        }
    )
    stats: dict[str, Any] = field(
        default_factory=lambda: {'ignored': [], 'interval': DAY, 'enabled': True, 'ignored_enabled': False}
    )
    next_id: int = 1700000000
    next_uid: int = 1

    @classmethod
    def in_first_run(cls) -> Instance:
        """An instance started with no configuration file (item 11)."""
        return cls(accounts=[], web=None, wizard=SETUP_PORT)

    def restart(self) -> None:
        """Start the process again: on its file, configured; with none, in a clean first run (item 14)."""
        if self.web is None:
            self.accounts, self.wizard, self.half_applied = [], SETUP_PORT, False
        else:
            self.wizard, self.installed_here = None, False
        # The limiter's block is held in memory.
        self.failures = 0

    def writes(self) -> list[tuple[str, str, Any]]:
        """Every request but a GET."""
        return [request for request in self.requests if request[0] != 'GET']

    def credentialed(self) -> list[Call]:
        """Every connection attempt that carried a login."""
        return [call for call in self.calls if call.auth is not None]

    def answer(
        self, session: FakeSession, method: str, url: str, body: Any, *, as_json: bool, allow_redirects: bool
    ) -> FakeResponse:
        parts = urlsplit(url)
        port = parts.port or API_PORT
        path = url.split('/control/', 1)[1]
        credentials = session.credentials()
        auth = (
            None
            if credentials is None
            else (credentials[0].decode(errors='replace'), credentials[1].decode(errors='replace'))
        )
        self.calls.append(Call(method, port, path, auth))
        if session not in self.opened:
            self.opened.append(session)
        if port in self.dropped:
            raise requests.ConnectTimeout(f'connecting to {url} timed out')
        if self.web is not None and port == self.web[1] and self.web[0] in ('0.0.0.0', parts.hostname):
            if self.rebinding:
                self.rebinding -= 1
                raise requests.ConnectionError(f'connecting to {url}: connection refused')
            return self._api(credentials, method, url, path, body, as_json=as_json)
        if port == self.wizard:
            return self._wizard(method, url, path, body, as_json=as_json, allow_redirects=allow_redirects)
        raise requests.ConnectionError(f'connecting to {url}: connection refused')

    def _api(
        self, credentials: tuple[bytes, bytes] | None, method: str, url: str, path: str, body: Any, *, as_json: bool
    ) -> FakeResponse:
        """What the configuration's web server answers."""
        self.requests.append((method, path, body))
        if method == 'POST':
            self.posts.append((path.rsplit('/', 1)[-1], body))
        if path.startswith('install/'):
            # Public, so answered before any login is asked for (item 13).
            if self.installed_here:
                return FakeResponse(url, None, 403, 'application is already configured')
            return FakeResponse(url, None, 404, '404 page not found')
        if self.accounts and not self._admitted(credentials):
            return FakeResponse(url, None, 401, 'Unauthorized')
        if path in self.refusing:
            return FakeResponse(url, None, REFUSED, 'Unauthorized')
        if method != 'GET' and not as_json:
            return FakeResponse(url, None, 415, 'only content-type application/json is allowed')
        try:
            self._integers(path, body)
            payload = self._route(method, path, copy.deepcopy(body))
        except Refusal as refused:
            return FakeResponse(url, None, refused.status, refused.reason)
        return FakeResponse(url, copy.deepcopy(payload), 200, 'OK')

    def _admitted(self, credentials: tuple[bytes, bytes] | None) -> bool:
        """Whether a request's login opens a `/control/` path, counted by the limiter (item 15).

        The accounts hold what `configure` received as JSON, so a login matches
        as the UTF-8 of each half, against the bytes basic authentication
        carried, split at their first colon.
        """
        if credentials is None:
            return False
        if self.failures >= LIMIT:
            return False
        if credentials in [(name.encode(), password.encode()) for name, password in self.accounts]:
            self.failures = 0
            return True
        self.failures += 1
        return False

    def _wizard(
        self, method: str, url: str, path: str, body: Any, *, as_json: bool, allow_redirects: bool
    ) -> FakeResponse:
        """What the setup wizard answers, to anyone (item 11)."""
        self.requests.append((method, path, body))
        if path == 'install/get_addresses' and method == 'GET':
            return FakeResponse(url, {'interfaces': {}, 'version': 'v1.0.3', 'web_port': 80, 'dns_port': 53})
        if path == 'install/configure':
            return self._configure(url, method, body, as_json=as_json)
        if allow_redirects:
            # The redirect's target redirects again.
            raise requests.TooManyRedirects('Exceeded 30 redirects.')
        folder = path.rpartition('/')[0]
        location = f'/control/{folder}/install.html' if folder else '/control/install.html'
        return FakeResponse(url, None, 302, '', {'Location': location})

    def _configure(self, url: str, method: str, body: Any, *, as_json: bool) -> FakeResponse:
        """`install/configure`, its refusals in the release's order (item 12)."""
        if method != 'POST':
            return FakeResponse(url, None, 405, 'Method Not Allowed')
        if not as_json:
            return FakeResponse(url, None, 415, 'only content-type application/json is allowed')
        try:
            web, dns = cast('dict[str, Any]', body['web']), cast('dict[str, Any]', body['dns'])
            username, password = str(body.get('username', '')), str(body['password'])
            for part in (web, dns):
                _ = ipaddress.ip_address(part['ip'])
                if not isinstance(part['port'], int):
                    raise TypeError(part['port'])
        except (KeyError, TypeError, ValueError) as unparsed:
            return FakeResponse(url, None, 400, f'parsing request: {unparsed}')
        if not web['port'] or not dns['port']:
            return FakeResponse(url, None, 400, 'ports cannot be 0')
        if body.get('language', '') not in ('', 'en'):
            return FakeResponse(url, None, 400, f'unknown language: "{body["language"]}"')
        if web['ip'] != '0.0.0.0' and web['ip'] not in self.addresses:
            reason = f'listen tcp {web["ip"]}:{web["port"]}: bind: cannot assign requested address'
            return FakeResponse(url, None, 400, f'checking address {web["ip"]}:{web["port"]}: {reason}')
        if len(password) < 8:
            return FakeResponse(url, None, 422, 'password must be at least 8 symbols long')
        if dns['ip'] != '0.0.0.0' and dns['ip'] not in self.addresses:
            return FakeResponse(
                url, None, 400, f'listen udp {dns["ip"]}:{dns["port"]}: bind: cannot assign requested address'
            )
        if self.half_applied:
            return FakeResponse(url, None, 400, f'listen udp {dns["ip"]}:{dns["port"]}: bind: address already in use')
        # The account is added and the DNS server started before the file is written.
        self.accounts = [(username, password)]
        if not self.writable:
            self.half_applied, self.accounts = True, []
            return FakeResponse(
                url,
                None,
                500,
                "Couldn't write config: writing config file: open /data/adguard/.AdGuardHome.yaml: permission denied",
            )
        self.web, self.wizard, self.installed_here = (str(web['ip']), int(web['port'])), None, True
        return FakeResponse(url, None, 200, 'OK')

    def _integers(self, path: str, body: Any) -> None:
        if not isinstance(body, dict):
            return
        fields = cast('dict[str, Any]', body)
        if path == 'clients/update':
            fields = cast('dict[str, Any]', fields.get('data') or {})
        for key in INTEGERS.get('clients/add' if path == 'clients/update' else path, frozenset()):
            if isinstance(fields.get(key), float):
                raise Refusal(400, f'json: cannot unmarshal number {fields[key]} into {key}')

    def _route(self, method: str, path: str, body: Any) -> object:
        if method == 'GET':
            return self._get(path)
        if path == 'filtering/set_rules':
            self.user_rules = body.get('rules')
        elif path == 'filtering/config':
            if not 0 <= body.get('interval', 0) <= 365 * 24:
                raise Refusal(400, 'Unsupported interval')
            self.filtering_enabled, self.interval = bool(body.get('enabled')), body.get('interval', 0)
        elif path == 'filtering/add_url':
            self._add_url(body)
        elif path == 'filtering/remove_url':
            kind = self.whitelist_filters if body.get('whitelist') else self.filters
            kind[:] = [each for each in kind if each['url'] != body.get('url')]
        elif path == 'filtering/set_url':
            self._set_url(body)
        elif path in ('safebrowsing/enable', 'safebrowsing/disable'):
            self.safebrowsing = path.endswith('enable')
        elif path in ('parental/enable', 'parental/disable'):
            self.parental = path.endswith('enable')
        elif path == 'safesearch/settings':
            self.safe_search = {key: bool(body.get(key)) for key in SAFE_SEARCH_KEYS}
        elif path == 'blocked_services/update':
            self.blocked_services = {'ids': body.get('ids'), 'schedule': body.get('schedule') or dict(SCHEDULE)}
        elif path == 'dns_config':
            self._dns_config(body)
        elif path == 'protection':
            if body.get('enabled') and body.get('duration', 0) > 0:
                raise Refusal(400, 'Setting a duration is only allowed with protection disabling')
            self.dns['protection_enabled'], self.paused = bool(body.get('enabled')), body.get('duration', 0) > 0
        elif path == 'access/set':
            self._access_set(body)
        elif path == 'clients/add':
            self._clients_add(body)
        elif path == 'clients/update':
            self._clients_update(body)
        elif path == 'clients/delete':
            self._clients_delete(body)
        elif path in ('querylog/config/update', 'stats/config/update'):
            self._log_config(path.split('/', 1)[0], body)
        elif path == 'rewrite/settings/update':
            self.rewrites_enabled = bool(body.get('enabled'))
        else:
            raise AssertionError(f'the instance serves no {method} {path}')
        return None

    def _get(self, path: str) -> object:
        def listed(each: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
            return each or None

        match path:
            case 'filtering/status':
                return {
                    'filters': listed(self.filters),
                    'whitelist_filters': listed(self.whitelist_filters),
                    'user_rules': self.user_rules or None,
                    'interval': self.interval,
                    'enabled': self.filtering_enabled,
                }
            case 'safebrowsing/status':
                return {'enabled': self.safebrowsing}
            case 'parental/status':
                return {'enabled': self.parental}
            case 'safesearch/status':
                return self.safe_search
            case 'blocked_services/get':
                return self.blocked_services
            case 'dns_info':
                reported = dict(self.dns)
                if reported['upstream_mode'] == 'load_balance':
                    reported['upstream_mode'] = self.load_balancing
                reported['protection_enabled'] = self.dns['protection_enabled'] and not self.paused
                reported['protection_disabled_until'] = '2026-10-08T08:08:41Z' if self.paused else None
                reported['default_local_ptr_upstreams'] = ['8.8.8.8:53']
                return reported
            case 'access/list':
                return self.access
            case 'clients':
                return {
                    'clients': listed(
                        [{key: value for key, value in each.items() if key != 'uid'} for each in self.clients]
                    ),
                    'auto_clients': self.auto_clients,
                    'supported_tags': ['device_gameconsole', 'device_pc', 'os_linux', 'user_child'],
                }
            case 'querylog/config':
                return self.querylog
            case 'stats/config':
                return self.stats
            case 'rewrite/list':
                return [{**entry, 'enabled': entry.get('enabled', True)} for entry in self.entries]
            case 'rewrite/settings':
                return {'enabled': self.rewrites_enabled}
            case 'status':
                return {'version': 'v1.0.3', 'running': True, 'protection_enabled': self.dns['protection_enabled']}
            case _:
                raise AssertionError(f'the instance serves no GET {path}')

    def _add_url(self, body: dict[str, Any]) -> None:
        url = body.get('url')
        if not _is_http(url):
            raise Refusal(400, f'checking filter: {url!r} is not an HTTP(S) URL')
        if any(each['url'] == url for each in (*self.filters, *self.whitelist_filters)):
            raise Refusal(400, f'Filter with URL {url!r}: url already exists')
        if url not in self.fetchable:
            raise Refusal(400, f'Couldn\'t fetch filter from URL "{url}": {UNFETCHED}')
        if not self.fetchable[str(url)]:
            raise Refusal(400, f'Filter with URL "{url}" is invalid (maybe it points to blank page?)')
        kind = self.whitelist_filters if body.get('whitelist') else self.filters
        self.next_id += 1
        kind.append(
            {
                'url': url,
                'name': body.get('name'),
                'id': self.next_id,
                'rules_count': self.fetchable[str(url)],
                'enabled': True,
            }
        )

    def _set_url(self, body: dict[str, Any]) -> None:
        data = body.get('data')
        if data is None:
            raise Refusal(400, 'data is absent')
        if not _is_http(data.get('url')):
            raise Refusal(400, 'invalid url')
        kind = self.whitelist_filters if body.get('whitelist') else self.filters
        held = next((each for each in kind if each['url'] == body.get('url')), None)
        if held is None:
            raise Refusal(400, "url doesn't exist")
        moved = data['url'] != held['url']
        if moved and any(each['url'] == data['url'] for each in (*self.filters, *self.whitelist_filters)):
            raise Refusal(400, 'url already exists')
        switched_on = bool(data.get('enabled')) and not held['enabled']
        if data.get('enabled') and (moved or switched_on) and not self.fetchable.get(data['url']):
            raise Refusal(400, UNFETCHED)
        held.update(name=data.get('name'), url=data['url'], enabled=bool(data.get('enabled')))

    def _dns_config(self, body: dict[str, Any]) -> None:
        mode = body.get('blocking_mode')
        if mode is not None and mode not in ('default', 'refused', 'nxdomain', 'null_ip', 'custom_ip'):
            raise Refusal(400, f'bad blocking mode {mode!r}')
        if mode == 'custom_ip':
            for key, version in (('blocking_ipv4', 4), ('blocking_ipv6', 6)):
                try:
                    valid = ipaddress.ip_address(body.get(key) or '').version == version
                except ValueError:
                    valid = False
                if not valid:
                    raise Refusal(400, f'{key} must be valid ipv{version} on custom_ip blocking_mode')
        upstream_mode = body.get('upstream_mode')
        if upstream_mode is not None and upstream_mode not in ('load_balance', 'parallel', 'fastest_addr'):
            raise Refusal(400, f'upstream_mode: incorrect value {upstream_mode!r}')
        if body.get('upstream_timeout', 1) < 1:
            raise Refusal(400, 'upstream_timeout: less than 1')
        restart = bool(RESTARTS_IF_PRESENT & set(body)) or any(
            key in body and body[key] != self.dns[key] for key in ('ratelimit', 'upstream_timeout')
        )
        for key, value in body.items():
            if key in ('blocking_ipv4', 'blocking_ipv6') and mode != 'custom_ip':
                continue
            if key == 'edns_cs_custom_ip' and not body.get('edns_cs_use_custom'):
                continue
            self.dns[key] = value
        self.restarts += restart

    def _access_set(self, body: dict[str, Any]) -> None:
        lists = {key: body.get(key) for key in ('allowed_clients', 'disallowed_clients', 'blocked_hosts')}
        for key, held in lists.items():
            if held is not None and len({str(each).lower() for each in held}) != len(held):
                raise Refusal(400, f'validating {key}: duplicated values')
        if set(lists['allowed_clients'] or ()) & set(lists['disallowed_clients'] or ()):
            raise Refusal(400, 'items in allowed and disallowed clients intersect')
        self.access = lists

    def _client(self, body: dict[str, Any]) -> dict[str, Any]:
        """A client rebuilt from a request body alone, as `jsonToClient` does with no previous client."""
        if not body.get('name'):
            raise Refusal(400, 'empty name')
        ids = _sorted_ids(list(body.get('ids') or []))
        if not ids:
            raise Refusal(400, 'id required')
        safe_search = cast('dict[str, Any]', body.get('safe_search') or {})
        rebuilt: dict[str, Any] = {
            'safe_search': {key: bool(safe_search.get(key)) for key in SAFE_SEARCH_KEYS},
            'blocked_services_schedule': body.get('blocked_services_schedule') or dict(SCHEDULE),
            'name': body['name'],
            'blocked_services': body.get('blocked_services'),
            'ids': ids,
            'tags': sorted(body.get('tags') or []) or None,
            'upstreams': body.get('upstreams'),
            'filtering_enabled': bool(body.get('filtering_enabled')),
            'parental_enabled': bool(body.get('parental_enabled')),
            'safebrowsing_enabled': bool(body.get('safebrowsing_enabled')),
            'use_global_blocked_services': bool(body.get('use_global_blocked_services')),
            'use_global_settings': bool(body.get('use_global_settings')),
            'upstreams_cache_size': body.get('upstreams_cache_size', 0)
            if body.get('upstreams_cache_enabled') is not None
            else 0,
        }
        for flag in CLIENT_FLAGS:
            # A `null` NullBool takes the previous client's value, and the
            # instance hands it none: it becomes false.
            rebuilt[flag] = body.get(flag) is True
        return rebuilt

    def _clashes(self, client: dict[str, Any], uid: int | None) -> None:
        for other in self.clients:
            if other['uid'] == uid:
                continue
            if other['name'] == client['name']:
                raise Refusal(400, f'another client uses the same name {client["name"]!r}')
            if shared := set(other['ids']) & set(client['ids']):
                raise Refusal(400, f'another client {other["name"]!r} uses the same id {sorted(shared)[0]!r}')

    def _clients_add(self, body: dict[str, Any]) -> None:
        client = self._client(body)
        self._clashes(client, None)
        self.next_uid += 1
        self.clients.append({**client, 'uid': self.next_uid})
        self.clients.sort(key=lambda each: each['name'])

    def _clients_update(self, body: dict[str, Any]) -> None:
        if not body.get('name'):
            raise Refusal(400, 'Invalid request')
        client = self._client(body.get('data') or {})
        stored = next((each for each in self.clients if each['name'] == body['name']), None)
        if stored is None:
            raise Refusal(400, f'client {body["name"]!r} is not found')
        self._clashes(client, stored['uid'])
        stored.clear()
        stored.update(client, uid=stored.get('uid') or 0)
        self.clients.sort(key=lambda each: each['name'])

    def _clients_delete(self, body: dict[str, Any]) -> None:
        if not body.get('name'):
            raise Refusal(400, "client's name must be non-empty")
        if not any(each['name'] == body['name'] for each in self.clients):
            raise Refusal(400, 'Client not found')
        self.clients = [each for each in self.clients if each['name'] != body['name']]

    def _log_config(self, which: str, body: dict[str, Any]) -> None:
        if body.get('enabled') is None:
            raise Refusal(422, 'enabled is null')
        if which == 'querylog' and body.get('anonymize_client_ip') is None:
            raise Refusal(422, 'anonymize_client_ip is null')
        if not 60 * 60 * 1000 <= body.get('interval', 0) <= 365 * DAY:
            raise Refusal(422, 'unsupported interval')
        keys = ('ignored', 'interval', 'enabled', 'ignored_enabled') + (
            ('anonymize_client_ip',) if which == 'querylog' else ()
        )
        held = {key: body.get(key) for key in keys}
        held['ignored'] = held['ignored'] or []
        if held['ignored_enabled'] is None:
            held['ignored_enabled'] = bool(held['ignored'])
        setattr(self, which, held)


@dataclass
class Network:
    """The instances, by the host each is reached at."""

    boxes: dict[str, Instance] = field(default_factory=dict[str, Instance])

    def session(self) -> FakeSession:
        """A `requests.Session`, as the provider builds one."""
        return FakeSession(self)

    def answer(
        self, session: FakeSession, method: str, url: str, body: Any, *, as_json: bool, allow_redirects: bool
    ) -> FakeResponse:
        box = self.boxes.get(urlsplit(url).hostname or '')
        if box is None:
            raise requests.ConnectionError(f'connecting to {url}: no route to host')
        return box.answer(session, method, url, body, as_json=as_json, allow_redirects=allow_redirects)


class FakeSession:
    def __init__(self, network: Network) -> None:
        self.network: Network = network
        self.auth: tuple[str, str] | AuthBase | None = None

    def credentials(self) -> tuple[bytes, bytes] | None:
        """The bytes a request's basic authentication carries, written by `requests` itself, split at the first colon."""
        if self.auth is None:
            return None
        auth = HTTPBasicAuth(*self.auth) if isinstance(self.auth, tuple) else self.auth
        prepared = requests.PreparedRequest()
        prepared.prepare_headers({})
        header = cast('Any', auth)(prepared).headers['Authorization']
        username, _, password = base64.b64decode(str(header).removeprefix('Basic ')).partition(b':')
        return username, password

    def get(self, url: str, timeout: int = 0, allow_redirects: bool = True) -> FakeResponse:
        return self.network.answer(self, 'GET', url, None, as_json=True, allow_redirects=allow_redirects)

    def post(
        self,
        url: str,
        json: Any = None,
        data: Any = None,
        headers: dict[str, str] | None = None,
        timeout: int = 0,
        allow_redirects: bool = True,
    ) -> FakeResponse:
        sent_json = data is None and (headers or {}).get('Content-Type', 'application/json') == 'application/json'
        return self.network.answer(
            self, 'POST', url, data if json is None else json, as_json=sent_json, allow_redirects=allow_redirects
        )

    def put(self, url: str, json: Any = None, timeout: int = 0, allow_redirects: bool = True) -> FakeResponse:
        return self.network.answer(self, 'PUT', url, json, as_json=True, allow_redirects=allow_redirects)


@pytest.fixture(autouse=True)
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    """What every session the provider opens reaches."""
    served = Network()
    monkeypatch.setattr(requests, 'Session', served.session)
    return served


@pytest.fixture(autouse=True)
def instance(network: Network) -> Instance:
    """The instance the provider reaches at either of its addresses, configured, unless a case changes it."""
    served = Instance()
    network.boxes.update({'10.0.5.3': served, '10.0.5.30': served})
    return served


@pytest.fixture
def first_run(network: Network) -> Instance:
    """The instance the provider reaches, started with no configuration file instead."""
    served = Instance.in_first_run()
    network.boxes.update({'10.0.5.3': served, '10.0.5.30': served})
    return served


@dataclass
class SimulatedClock:
    """A clock only the wait moves: each `sleep` advances it by what was asked, and is recorded."""

    now: float = 0.0
    slept: list[float] = field(default_factory=list[float])

    def monotonic(self) -> float:
        return self.now

    def sleep(self, interval: float) -> None:
        self.slept.append(interval)
        self.now += interval


@pytest.fixture(autouse=True)
def unhurried(monkeypatch: pytest.MonkeyPatch) -> SimulatedClock:
    """The rebind wait's clock: `configuration`'s own name `time`, and nothing else's."""
    clock = SimulatedClock()
    monkeypatch.setattr(configuration, 'time', clock)
    return clock


# --------------------------------------------------------------------------
# What the resource declares, and a hand edit of each section.

SAFE_SEARCH: dict[str, Any] = dict(FRESH_SAFE_SEARCH)

# Every section declared below differs from what a fresh instance holds, so a
# converge that skipped any one write would leave it unconverged; and each hand
# edit moves the instance to a third value.
DNS: dict[str, Any] = {
    **FRESH_DNS,
    'upstream_dns': ['https://dns.quad9.net/dns-query', '[/home.arpa/]10.0.5.1', '[/10.in-addr.arpa/]10.0.5.1'],
    'bootstrap_dns': ['9.9.9.9', '1.1.1.1'],
    'ratelimit': 30,
    'cache_optimistic': True,
}
ACCESS: dict[str, Any] = {
    'allowed_clients': [],
    'disallowed_clients': ['192.0.2.66'],
    'blocked_hosts': ['version.bind'],
}
LOGS: dict[str, Any] = {
    'querylog': {
        'enabled': True,
        'interval': 30 * DAY,
        'anonymize_client_ip': True,
        'ignored': ['quiet.example'],
        'ignored_enabled': True,
    },
    'stats': {'enabled': True, 'interval': 7 * DAY, 'ignored': [], 'ignored_enabled': False},
}
PS4: dict[str, Any] = {
    'name': 'PS4',
    'ids': ['aa:bb:cc:00:00:02', 'aa:bb:cc:00:00:01'],
    'tags': ['device_gameconsole'],
    'upstreams': [],
    'use_global_settings': True,
    'filtering_enabled': True,
    'parental_enabled': False,
    'safebrowsing_enabled': False,
    'safe_search': SAFE_SEARCH,
    'use_global_blocked_services': True,
    'blocked_services': [],
    'blocked_services_schedule': SCHEDULE,
    'ignore_querylog': True,
    'ignore_statistics': False,
    'upstreams_cache_enabled': False,
    'upstreams_cache_size': 0,
}
RULES = [
    '! Declared by the dns stack: an edit here is overwritten.',
    '|tube^$dnsrewrite=NOERROR;A;192.168.71.1',
    '||psn.example^$client=PS4',
]

#: A configuration of every section, as `adguard.Configuration` holds one.
DECLARED: dict[str, Any] = {
    'rules': RULES,
    'dns': DNS,
    'access': ACCESS,
    'filtering': {'enabled': True, 'interval': 72},
    'safebrowsing': {'enabled': True},
    'parental': {'enabled': True},
    'safe_search': {**FRESH_SAFE_SEARCH, 'enabled': True, 'google': False},
    'blocked_services': {'ids': ['tiktok'], 'schedule': {'time_zone': 'Europe/London'}},
    # Out of URL order, which is the order the instance is read in.
    'filters': [
        {'url': LIST_ONE, 'name': 'one', 'enabled': False},
        {'url': DNS_FILTER, 'name': 'AdGuard DNS filter, declared', 'enabled': True},
    ],
    'whitelist_filters': [{'url': ALLOW, 'name': 'allow', 'enabled': True}],
    'clients': [PS4],
    **LOGS,
}


def _edit_list_name(instance: Instance) -> None:
    instance.filters[0]['name'] = 'renamed by hand'


def _edit_client(instance: Instance) -> None:
    instance.clients[0]['filtering_enabled'] = False


#: A hand edit of each section, made on an instance that holds `DECLARED`.
EDITS: dict[str, Callable[[Instance], None]] = {
    'dns': lambda instance: instance.dns.update(ratelimit=40),
    'access': lambda instance: instance.access.update(blocked_hosts=['id.server']),
    'filtering': lambda instance: setattr(instance, 'interval', 168),
    'safebrowsing': lambda instance: setattr(instance, 'safebrowsing', False),
    'parental': lambda instance: setattr(instance, 'parental', False),
    'safe_search': lambda instance: instance.safe_search.update(youtube=False),
    'blocked_services': lambda instance: setattr(
        instance, 'blocked_services', {'ids': ['youtube'], 'schedule': {'time_zone': 'UTC'}}
    ),
    'filters': _edit_list_name,
    'whitelist_filters': lambda instance: instance.whitelist_filters.clear(),
    'clients': _edit_client,
    'querylog': lambda instance: instance.querylog.update(interval=DAY),
    'stats': lambda instance: instance.stats.update(interval=30 * DAY),
    'rules': lambda instance: setattr(instance, 'user_rules', ['|tube^$dnsrewrite=NOERROR;A;192.168.71.9']),
    'rewrites_enabled': lambda instance: setattr(instance, 'rewrites_enabled', True),
    'rewrites': lambda instance: setattr(instance, 'entries', [{'domain': 'tube.ucw.phd', 'answer': '192.168.71.9'}]),
}

#: Every path a read asks.
READS = (
    'dns_info',
    'access/list',
    'filtering/status',
    'safebrowsing/status',
    'parental/status',
    'safesearch/status',
    'blocked_services/get',
    'clients',
    'querylog/config',
    'stats/config',
    'rewrite/list',
    'rewrite/settings',
)


def configured_provider(
    password: str = PASSWORD, username: str = USERNAME
) -> configuration.AdGuardConfigurationProvider:
    """A provider as an operation receives one: revived, then handed the config.

    The login arrives already decrypted, which is what the plugin does with a
    secret configuration value before calling `configure`.
    """
    revived = configuration.AdGuardConfigurationProvider()
    revived.configure(
        dynamic.ConfigureRequest(
            config=dynamic.Config(
                {f'{PROJECT}:{adguard.USERNAME_CONFIG}': username, f'{PROJECT}:{adguard.PASSWORD_CONFIG}': password},
                PROJECT,
            )
        )
    )
    return revived


def as_engine(value: Any) -> Any:
    """`value` as the engine hands a property bag to a dynamic provider: every number a float."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return float(value)
    if isinstance(value, dict):
        return {key: as_engine(each) for key, each in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, list):
        return [as_engine(each) for each in value]  # pyright: ignore[reportUnknownVariableType]
    return value


def declared(
    sections: dict[str, Any] = DECLARED,
    *,
    endpoint: str = ENDPOINT,
    setup_endpoint: str = SETUP_ENDPOINT,
    instance: str = INSTANCE,
    listen: dict[str, Any] = LISTEN,
) -> dict[str, Any]:
    """The property bag `AdGuardConfiguration` declares, as the engine hands it to `check`."""
    return as_engine(
        {
            'instance': instance,
            'endpoint': endpoint,
            'setup_endpoint': setup_endpoint,
            'listen': listen,
            **sections,
            'rewrites_enabled': False,
            'rewrites': [],
        }
    )


def checked(
    sections: dict[str, Any] = DECLARED, *, password: str = PASSWORD, endpoint: str = ENDPOINT
) -> dict[str, Any]:
    """The inputs as the engine stores and compares them: what `check` returned."""
    result = configured_provider(password).check({}, declared(sections, endpoint=endpoint))
    assert not result.failures, [(failure.property, failure.reason) for failure in result.failures or []]
    return result.inputs


def created(sections: dict[str, Any] = DECLARED) -> dict[str, Any]:
    """The stored outputs of the resource created on the instance."""
    return dict(configured_provider().create(checked(sections)).outs or {})


def refreshed(stored: dict[str, Any]) -> dict[str, Any]:
    """What a refresh leaves as the stored outputs."""
    return dict(configured_provider().read(f'{INSTANCE}|configuration', stored).outs or {})


def drifted(stored: dict[str, Any], sections: dict[str, Any] = DECLARED) -> bool | None:
    """Whether a refreshing preview plans a change: refresh, then diff against the declaration."""
    return configured_provider().diff('an-id', refreshed(stored), checked(sections)).changes


def written(instance: Instance) -> list[str]:
    """The paths of every request but a GET the instance took."""
    return [path for _method, path, _body in instance.writes()]


def _recorder(said: list[str]) -> object:
    """A stand-in for `pulumi.log.info` that keeps each message in `said`."""

    def info(message: str, *_args: object, **_kwargs: object) -> None:
        said.append(message)

    return info


# --------------------------------------------------------------------------
# The lifecycle.


def test_a_create_converges_a_fresh_instance(instance: Instance) -> None:
    """Created on what a fresh v1.0.3 holds, the instance then reads back as declared.

    Every number reaches it as the float the engine hands over, which the
    stand-in refuses for an integer field, and the rule list goes as JSON,
    since any other body is answered with 415.
    """
    stored = created()

    assert drifted(stored) is False
    assert instance.user_rules == RULES


def test_a_converged_instance_is_adopted_with_no_writes(instance: Instance, monkeypatch: pytest.MonkeyPatch) -> None:
    """A create on an instance that holds the declaration writes nothing, and says it wrote nothing.

    It is what a resource declared over a running instance does on its first
    run: the converge compares against the instance, not against state.
    """
    _ = created()
    instance.requests.clear()
    said: list[str] = []
    monkeypatch.setattr(configuration.pulumi.log, 'info', _recorder(said))

    _ = created()

    assert instance.writes() == []
    assert not [line for line in said if line.startswith('writing')], said


def test_each_write_says_which_sections_it_brings_back(instance: Instance, monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the engine's diagnostics, before each write, naming the sections and the instance."""
    stored = created()
    EDITS['querylog'](instance)
    EDITS['filters'](instance)
    said: list[str] = []
    monkeypatch.setattr(configuration.pulumi.log, 'info', _recorder(said))

    _ = configured_provider().update('an-id', stored, checked())

    writing = [line for line in said if line.startswith('writing')]
    assert writing == [f'writing querylog on {INSTANCE}', f'writing filters on {INSTANCE}'], said


def test_a_plain_diff_with_no_declared_change_calls_the_instance_not_at_all(instance: Instance) -> None:
    """An unreachable UDM costs a `dns` preview nothing: `diff` compares state with the program."""
    news = checked()

    assert configured_provider().diff('an-id', news, news).changes is False
    assert instance.opened == []


@pytest.mark.parametrize('section', EDITS)
def test_a_hand_edit_is_drift_on_its_section(section: str, instance: Instance) -> None:
    """A refresh reports what the instance holds as the inputs, so the next diff renders the edit.

    Only the edited section differs from the declaration, so the preview names
    the section the edit was made in.
    """
    stored = created()
    EDITS[section](instance)

    result = configured_provider().read(f'{INSTANCE}|configuration', stored)

    assert result.inputs is not None
    assert result.inputs == result.outs
    news = checked()
    assert [prop for prop in configuration.PROPERTIES if result.inputs[prop] != news[prop]] == [section]
    assert configured_provider().diff('an-id', result.inputs, news).changes is True


def test_a_refresh_after_a_write_reads_back_the_inputs_and_the_outputs_state_holds(instance: Instance) -> None:
    """A refreshing preview of an instance that holds what was written marks nothing.

    The `[diff: …]` beside a refresh step compares the inputs state holds with
    the inputs `read` returns, and `--diff` prints the outputs that differ
    beside it. So both bags are held to what a refresh reads back: a section
    stored as declared rather than in normal form -- the lists or a client's
    identifiers in the declaration's order -- makes a clean refresh read as
    drift. Held after a create, and after an update that re-addressed it.
    """
    news = checked()
    stored = dict(configured_provider().create(news).outs or {})
    moved_news = checked(endpoint=MOVED)
    moved = dict(configured_provider().update('an-id', stored, moved_news).outs or {})

    for inputs, outputs in ((news, stored), (moved_news, moved)):
        result = configured_provider().read(f'{INSTANCE}|configuration', outputs)
        assert result.inputs == inputs
        assert result.outs == outputs


def test_a_moved_stamp_updates_with_no_write(instance: Instance) -> None:
    """A re-addressed instance, or a rotated login the instance was reset to, is recorded and written nothing."""
    olds = created()
    instance.requests.clear()
    rotated = 'a-rotated-secret'
    for news, password in ((checked(endpoint=MOVED), PASSWORD), (checked(password=rotated), rotated)):
        instance.accounts = [(USERNAME, password)]
        operations = configured_provider(password)

        assert operations.diff('an-id', olds, news).changes is True
        assert operations.diff('an-id', olds, news).replaces == []
        recorded = operations.update('an-id', olds, news).outs or {}
        assert {key: recorded[key] for key in configuration.RECORDED} == {
            key: news[key] for key in configuration.RECORDED
        }
    assert instance.writes() == []


def test_an_update_repairs_a_hand_edit_in_a_section_its_diff_did_not_name(instance: Instance) -> None:
    """The converge compares against the instance, so the whole declaration holds after any update."""
    stored = created()
    EDITS['stats'](instance)
    rules = [*RULES, '|photos^$dnsrewrite=NOERROR;A;192.168.71.1']
    instance.requests.clear()

    _ = configured_provider().update('an-id', stored, checked({**DECLARED, 'rules': rules}))

    assert written(instance) == ['stats/config/update', 'filtering/set_rules']
    assert drifted(stored, {**DECLARED, 'rules': rules}) is False


@pytest.mark.parametrize('path', READS)
def test_a_refused_read_raises(path: str, instance: Instance) -> None:
    """A refusal says nothing about what the instance holds, so it is never read as an empty instance."""
    stored = created()
    instance.refusing = {path}

    with pytest.raises(RuntimeError, match=f'{path} answered {REFUSED}'):
        _ = configured_provider().read('an-id', stored)


def test_a_changed_instance_replaces_and_calls_nothing(instance: Instance) -> None:
    olds = checked()
    news = checked() | {'instance': 'adguard-bob'}

    result = configured_provider().diff('an-id', olds, news)

    assert result.replaces == ['instance']
    assert result.delete_before_replace is False
    assert instance.opened == []


def test_an_input_still_unknown_is_an_unknown_diff(instance: Instance) -> None:
    news = checked() | {'rules': rpc.UNKNOWN}

    result = configured_provider().diff('an-id', checked(), news)

    assert result.changes is None
    assert not result.replaces
    assert instance.opened == []


def test_every_request_but_the_first_carries_the_configured_login(instance: Instance) -> None:
    """The classification's first request asks whether an account exists, with no credentials."""
    _ = created()

    assert {call.auth for call in instance.credentialed()} == {(USERNAME, PASSWORD)}
    assert [(call.path, call.auth) for call in instance.calls if call.auth is None] == [('status', None)]


# --------------------------------------------------------------------------
# The login, and the stamps that stand in for it.


def test_what_lands_in_state_is_a_provider_with_nothing_in_it() -> None:
    """Every resource stores a pickle of its provider; this one is a name, identical across a rotation."""
    one = serialized(configured_provider())
    rotated = serialized(configured_provider('rotated'))

    assert configured_provider().__getstate__() == {}
    assert one == rotated
    assert PASSWORD not in one
    assert len(one) < 256


def _session(username: str, password: str, endpoint: str = ENDPOINT) -> str:
    return configured_provider(password, username).check({}, declared(endpoint=endpoint)).inputs[configured.SESSION]


def test_the_session_stamp_moves_with_either_half_of_the_login_and_the_endpoint_and_never_holds_the_password() -> None:
    stamp = _session(USERNAME, PASSWORD)

    assert _session(USERNAME, PASSWORD) == stamp
    assert _session('other', PASSWORD) != stamp
    assert _session(USERNAME, 'another-secret') != stamp
    assert _session(USERNAME, PASSWORD, MOVED) != stamp
    assert PASSWORD not in stamp


def test_a_change_to_the_package_is_a_change_a_reader_can_see(monkeypatch: pytest.MonkeyPatch) -> None:
    """A provider is pickled by reference, so editing an operation moves nothing but the version."""
    shipped = configuration.VERSION
    olds = checked()
    monkeypatch.setattr(configuration, 'VERSION', f'{shipped}-next')
    news = checked()

    assert olds[configured.PROVIDER_VERSION] == shipped
    assert news[configured.PROVIDER_VERSION] == f'{shipped}-next'
    assert configured_provider().diff('an-id', olds, news).changes is True


def test_a_provider_that_was_never_configured_has_no_login_to_dial_with() -> None:
    with pytest.raises(AttributeError):
        _ = configuration.AdGuardConfigurationProvider().password


def test_a_missing_half_of_the_login_refuses_by_name() -> None:
    half = dynamic.Config({f'{PROJECT}:{adguard.USERNAME_CONFIG}': USERNAME}, PROJECT)

    with pytest.raises(ValueError, match=adguard.PASSWORD_CONFIG):
        configuration.AdGuardConfigurationProvider().configure(dynamic.ConfigureRequest(config=half))


@pytest.mark.parametrize('operation', ['read', 'create', 'update'])
def test_a_refused_login_sends_one_credentialed_request(operation: str, instance: Instance) -> None:
    """Every refused login counts toward the instance's limiter, and an operation classifies its instance once.

    A login rotated without a reset of the instance is refused here, at the
    update that would record it, and nothing is written.
    """
    stored = checked()
    provider = configured_provider('not-the-password')

    with pytest.raises(RuntimeError, match=adguard.PASSWORD_CONFIG):
        match operation:
            case 'read':
                _ = provider.read('an-id', stored)
            case 'create':
                _ = provider.create(stored)
            case _:
                _ = provider.update('an-id', stored, stored)

    assert len(instance.credentialed()) == 1
    assert instance.failures == 1
    assert instance.writes() == []


# --------------------------------------------------------------------------
# What `check` refuses: what the instance would take and then mishandle.


def _failures(
    sections: dict[str, Any] = DECLARED,
    *,
    username: str = USERNAME,
    endpoint: str = ENDPOINT,
    listen: dict[str, Any] = LISTEN,
    olds: dict[str, Any] | None = None,
) -> list[tuple[str, str]]:
    result = configured_provider(username=username).check(
        olds or {}, declared(sections, endpoint=endpoint, listen=listen)
    )
    return [(failure.property, failure.reason) for failure in result.failures or []]


@pytest.mark.parametrize(
    ('change', 'prop', 'reason'),
    [
        (
            {'sections': {**DECLARED, 'rules': ['||a.example^\n||b.example^']}},
            'rules',
            'rule 0 holds a line break',
        ),
        (
            {'endpoint': 'http://10.0.5.3:8080'},
            'endpoint',
            'endpoint http://10.0.5.3:8080 is not on listen.web.port 80',
        ),
        (
            {'listen': {**LISTEN, 'web': {'ip': '10.0.5.3', 'port': 80}}, 'endpoint': MOVED},
            'endpoint',
            'endpoint http://10.0.5.30:80 is not on listen.web.ip 10.0.5.3',
        ),
        (
            {'listen': {**LISTEN, 'dns': {'ip': '0.0.0.0', 'port': 80}}},
            'listen',
            'listen.web and listen.dns are on one port',
        ),
        (
            {'olds': declared(listen={**LISTEN, 'dns': {'ip': '10.0.5.3', 'port': 53}})},
            'listen',
            "Only an instance's first run sets it",
        ),
        (
            # Across both kinds, since the instance keeps a URL unique across them.
            {'sections': {**DECLARED, 'whitelist_filters': [{'url': LIST_ONE, 'name': 'again', 'enabled': True}]}},
            'whitelist_filters',
            f'url {LIST_ONE} is declared more than once',
        ),
        (
            {'sections': {**DECLARED, 'clients': [PS4, {**PS4, 'ids': ['192.168.1.77']}]}},
            'clients',
            'name PS4 is declared more than once',
        ),
    ],
    ids=['rule-line-break', 'endpoint-port', 'endpoint-host', 'one-port', 'listen-moved', 'url-twice', 'client-twice'],
)
def test_check_refuses_what_the_instance_would_take_and_mishandle(
    change: dict[str, Any], prop: str, reason: str
) -> None:
    failures = _failures(**change)

    assert [each for each, _reason in failures] == [prop], failures
    assert reason in failures[0][1], failures


def test_check_refuses_a_username_basic_authentication_cannot_carry_by_key_never_by_value() -> None:
    failures = _failures(username='ad:min')

    assert [prop for prop, _reason in failures] == [adguard.USERNAME_CONFIG]
    assert all('ad:min' not in reason and PASSWORD not in reason for _prop, reason in failures)


def test_check_accepts_the_declaration_and_an_unmoved_listen() -> None:
    assert _failures() == []
    assert _failures(olds=declared()) == []


def test_a_changed_listen_is_refused_in_a_preview_that_dials_nothing(instance: Instance) -> None:
    olds = checked()
    moved = {**LISTEN, 'dns': {'ip': '10.0.5.3', 'port': 53}}

    result = configured_provider().check(olds, declared(listen=moved))

    assert [failure.property for failure in result.failures or []] == ['listen']
    assert instance.opened == []


# --------------------------------------------------------------------------
# The rule list, and the rewrite list it guards.


def test_create_replaces_the_hand_kept_list_with_the_declared_one(instance: Instance) -> None:
    """The list is written whole: a hand-kept rule the declaration lacks is gone after the create."""
    instance.user_rules = ['||hand.example^', '|tube^$dnsrewrite=NOERROR;A;192.168.71.1']

    _ = created()

    assert instance.user_rules == RULES


@pytest.mark.parametrize(
    'live',
    [
        [RULES[1], RULES[0], RULES[2]],
        [RULES[0], '|tube^$dnsrewrite=NOERROR;A;192.168.71.9', RULES[2]],
        [RULES[0], '! a note typed in the UI', RULES[1], RULES[2]],
        RULES[1:],
    ],
    ids=['reordered', 'edited', 'commented', 'comment-removed'],
)
def test_a_reordered_edited_or_commented_live_list_is_drift(live: list[str], instance: Instance) -> None:
    stored = created()
    instance.user_rules = live

    assert drifted(stored) is True


def test_a_row_in_the_rewrite_list_refuses_the_rule_list_naming_the_row_and_the_sections_ahead_of_it_converge(
    instance: Instance,
) -> None:
    """The rewrite list answers before any rule, so rules written beside a row would not decide its name."""
    instance.entries = [{'domain': 'tube.ucw.phd', 'answer': '192.168.71.9'}]
    instance.user_rules = ['||hand.example^']

    with pytest.raises(RuntimeError, match=r'tube\.ucw\.phd -> 192\.168\.71\.9'):
        _ = created()

    assert instance.user_rules == ['||hand.example^']
    assert 'filtering/set_rules' not in written(instance)
    held = configuration.read_instance(api.Api(ENDPOINT, USERNAME, PASSWORD))
    news = checked()
    assert {prop for prop in configuration.PROPERTIES if held[prop] != news[prop]} <= {
        'rules',
        'rewrites',
        'filters',
        'whitelist_filters',
    }


def test_the_rewrite_switch_the_setup_leaves_on_is_turned_off(instance: Instance) -> None:
    """A rebuilt instance comes up with the rewrite list on, so the declaration is what turns it off."""
    assert instance.rewrites_enabled is True

    _ = created()

    assert instance.rewrites_enabled is False
    assert ('PUT', 'rewrite/settings/update', {'enabled': False}) in instance.requests


# --------------------------------------------------------------------------
# The DNS server.


def test_one_dns_config_request_per_write_carrying_every_field_but_protection(instance: Instance) -> None:
    """One restart, and no half-applied set: the instance validates a request whole before applying any of it."""
    stored = created()
    instance.requests.clear()
    instance.restarts = 0
    changed = {**DNS, 'cache_optimistic': False, 'upstream_dns': ['https://dns.quad9.net/dns-query']}

    _ = configured_provider().update('an-id', stored, checked({**DECLARED, 'dns': changed}))

    sent = [body for _method, path, body in instance.requests if path == 'dns_config']
    assert len(sent) == 1
    assert set(sent[0]) == set(DNS) - {'protection_enabled'}
    assert instance.restarts == 1
    assert instance.dns['cache_optimistic'] is False


def test_the_empty_mode_an_instance_on_0_107_reads_is_load_balancing(instance: Instance) -> None:
    """While one instance is on 0.107, the declaration both are handed is no drift on it."""
    instance.load_balancing = ''
    stored = created()

    assert drifted(stored) is False


def test_a_protection_change_alone_restarts_nothing(instance: Instance) -> None:
    stored = created()
    instance.requests.clear()
    instance.restarts = 0

    _ = configured_provider().update(
        'an-id', stored, checked({**DECLARED, 'dns': {**DNS, 'protection_enabled': False}})
    )

    assert written(instance) == ['protection']
    assert instance.restarts == 0


def test_a_pause_is_ended_through_the_protection_endpoint(instance: Instance) -> None:
    """`dns_config`'s `protection_enabled` leaves a UI pause standing; only `/control/protection` ends it."""
    stored = created()
    instance.dns['protection_enabled'], instance.paused = False, True

    _ = configured_provider().update('an-id', refreshed(stored), checked())

    assert not instance.paused
    assert drifted(stored) is False


def test_the_blocking_addresses_count_only_under_the_custom_ip_mode(instance: Instance) -> None:
    """The instance takes the addresses only under `custom_ip`, so elsewhere they are not compared."""
    stored = created()
    instance.dns.update(blocking_ipv4='192.0.2.1', blocking_ipv6='2001:db8::1')

    assert drifted(stored) is False


@pytest.mark.parametrize(
    ('dns', 'edit'),
    [
        (
            {**DNS, 'blocking_mode': 'custom_ip', 'blocking_ipv4': '192.0.2.1', 'blocking_ipv6': '2001:db8::1'},
            {'blocking_ipv4': '192.0.2.9'},
        ),
        (
            {**DNS, 'edns_cs_enabled': True, 'edns_cs_use_custom': True, 'edns_cs_custom_ip': '198.51.100.1'},
            {'edns_cs_custom_ip': '198.51.100.9'},
        ),
    ],
    ids=['custom-ip-blocking', 'edns-custom-address'],
)
def test_a_changed_address_is_drift_while_the_instance_uses_it(
    dns: dict[str, Any], edit: dict[str, Any], instance: Instance
) -> None:
    sections = {**DECLARED, 'dns': dns}
    stored = created(sections)
    instance.dns.update(edit)

    assert drifted(stored, sections) is True

    _ = configured_provider().update('an-id', refreshed(stored), checked(sections))

    assert {key: instance.dns[key] for key in edit} == {key: dns[key] for key in edit}


# --------------------------------------------------------------------------
# What an update writes.


#: A change to one section, and the paths an update writes for it.
UPDATES: list[tuple[str, Any, list[str]]] = [
    ('dns', {**DNS, 'cache_ttl_min': 60}, ['dns_config']),
    ('access', {**ACCESS, 'blocked_hosts': ['hostname.bind']}, ['access/set']),
    ('filtering', {'enabled': True, 'interval': 12}, ['filtering/config']),
    ('safebrowsing', {'enabled': False}, ['safebrowsing/disable']),
    ('parental', {'enabled': False}, ['parental/disable']),
    ('safe_search', {**DECLARED['safe_search'], 'bing': False}, ['safesearch/settings']),
    (
        'blocked_services',
        {'ids': ['tiktok', 'youtube'], 'schedule': {'time_zone': 'Europe/London'}},
        ['blocked_services/update'],
    ),
    (
        'filters',
        [{**DECLARED['filters'][0], 'enabled': True}, DECLARED['filters'][1]],
        ['filtering/set_url'],
    ),
    ('clients', [{**PS4, 'filtering_enabled': False}], ['clients/update']),
    ('querylog', {**LOGS['querylog'], 'interval': 7 * DAY}, ['querylog/config/update']),
    ('stats', {**LOGS['stats'], 'interval': DAY}, ['stats/config/update']),
    ('rules', [*RULES, '|photos^$dnsrewrite=NOERROR;A;192.168.71.1'], ['filtering/set_rules']),
]


@pytest.mark.parametrize(('section', 'value', 'writes'), UPDATES, ids=[section for section, *_ in UPDATES])
def test_a_change_confined_to_one_section_writes_that_sections_endpoint_and_no_other(
    section: str, value: Any, writes: list[str], instance: Instance
) -> None:
    sections = {**DECLARED, section: value}
    stored = created()
    instance.requests.clear()

    _ = configured_provider().update('an-id', stored, checked(sections))

    assert written(instance) == writes
    assert drifted(stored, sections) is False


def test_settings_and_protection_changed_together_send_both_requests(instance: Instance) -> None:
    sections = {**DECLARED, 'dns': {**DNS, 'cache_ttl_min': 60, 'protection_enabled': False}}
    stored = created()
    instance.requests.clear()

    _ = configured_provider().update('an-id', stored, checked(sections))

    assert written(instance) == ['dns_config', 'protection']
    assert drifted(stored, sections) is False


# --------------------------------------------------------------------------
# The filter lists.


def _lists(filters: list[dict[str, Any]], allow: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {**DECLARED, 'filters': filters, 'whitelist_filters': allow or []}


def test_a_list_declared_disabled_is_added_then_disabled(instance: Instance) -> None:
    """`add_url` stores every list enabled, and carries no switch to say otherwise."""
    _ = created(_lists([{'url': LIST_ONE, 'name': 'one', 'enabled': False}]))

    assert [each['enabled'] for each in instance.filters if each['url'] == LIST_ONE] == [False]
    lists = [path for path in written(instance) if path.startswith('filtering/') and path.endswith('_url')]
    assert lists[:2] == ['filtering/add_url', 'filtering/set_url']


def test_the_default_lists_of_a_fresh_instance_are_adopted_not_added_again(instance: Instance) -> None:
    """Its first run leaves two lists of the registry; a declaration naming them sets them, and a second add is refused."""
    sections = _lists(
        [
            {'url': DNS_FILTER, 'name': 'AdGuard DNS filter', 'enabled': True},
            {'url': ADAWAY, 'name': 'AdAway Default Blocklist', 'enabled': True},
        ]
    )

    stored = created(sections)

    assert [path for path in written(instance) if path.endswith('_url')] == ['filtering/set_url']
    assert drifted(stored, sections) is False


def test_adds_come_before_removes(instance: Instance) -> None:
    """Replacing one list with another leaves no moment with neither."""
    stored = created(_lists([{'url': DNS_FILTER, 'name': 'AdGuard DNS filter', 'enabled': True}]))
    instance.requests.clear()

    _ = configured_provider().update(
        'an-id', stored, checked(_lists([{'url': LIST_ONE, 'name': 'one', 'enabled': True}]))
    )

    assert [(path, body['url']) for _method, path, body in instance.writes()] == [
        ('filtering/add_url', LIST_ONE),
        ('filtering/remove_url', DNS_FILTER),
    ]


def test_a_fresh_instance_lacks_only_the_lists_that_are_away_and_the_next_run_writes_only_those(
    first_run: Instance,
) -> None:
    """The run fails naming both, the one the instance lacks and the one it holds disabled from its first run.

    The one it lacks is declared disabled, which takes a second request once it is added.
    """
    away = {ADAWAY, LIST_ONE}
    sections = _lists(
        [{'url': url, 'name': url, 'enabled': url != LIST_ONE} for url in (DNS_FILTER, ADAWAY, LIST_ONE)],
        [{'url': ALLOW, 'name': 'allow', 'enabled': True}],
    )
    served = {url: first_run.fetchable.pop(url) for url in away}

    with pytest.raises(RuntimeError) as failed:
        _ = created(sections)

    assert all(url in str(failed.value) for url in away)
    held, news = configuration.read_instance(api.Api(ENDPOINT, USERNAME, PASSWORD)), checked(sections)
    assert {prop for prop in configuration.PROPERTIES if held[prop] != news[prop]} == {'filters'}
    assert {each['url'] for each in news['filters'] if each not in held['filters']} == away
    first_run.fetchable.update(served)
    first_run.requests.clear()

    stored = created(sections)

    assert sorted((path, body['url']) for _method, path, body in first_run.writes()) == [
        ('filtering/add_url', LIST_ONE),
        ('filtering/set_url', ADAWAY),
        ('filtering/set_url', LIST_ONE),
    ]
    assert drifted(stored, sections) is False


def test_a_refused_list_leaves_in_force_the_lists_it_may_replace(instance: Instance) -> None:
    """None is turned off, removed, or moved to the other kind."""
    off, _removed, moved = held = [{'url': url, 'name': url, 'enabled': True} for url in (DNS_FILTER, ADAWAY, ALLOW)]
    stored = created(_lists(held))
    del instance.fetchable[LIST_ONE]
    replaced = _lists([{**off, 'enabled': False}, {'url': LIST_ONE, 'name': 'one', 'enabled': True}], [moved])

    with pytest.raises(RuntimeError, match=re.escape(LIST_ONE)):
        _ = configured_provider().update('an-id', stored, checked(replaced))

    assert {each['url'] for each in instance.filters if each['enabled']} == {each['url'] for each in held}


def test_a_list_is_not_turned_off_where_the_one_turned_on_for_it_is_refused(instance: Instance) -> None:
    on, off = ({'url': url, 'name': url, 'enabled': url == DNS_FILTER} for url in (DNS_FILTER, ADAWAY))
    stored = created(_lists([on, off]))
    del instance.fetchable[ADAWAY]

    with pytest.raises(RuntimeError, match=re.escape(ADAWAY)):
        _ = configured_provider().update(
            'an-id', stored, checked(_lists([{**on, 'enabled': False}, {**off, 'enabled': True}]))
        )

    assert {each['url'] for each in instance.filters if each['enabled']} == {DNS_FILTER}


def test_a_login_refused_at_a_list_is_sent_with_no_other_list(instance: Instance) -> None:
    """Each refused login counts towards the instance's block of the caller."""
    instance.refusing.add('filtering/add_url')

    with pytest.raises(RuntimeError):
        _ = created(_lists([{'url': url, 'name': url, 'enabled': True} for url in (LIST_ONE, ALLOW)]))

    assert written(instance).count('filtering/add_url') == 1


def test_list_order_is_not_drift(instance: Instance) -> None:
    sections = _lists(
        [
            {'url': ADAWAY, 'name': 'AdAway Default Blocklist', 'enabled': False},
            {'url': DNS_FILTER, 'name': 'AdGuard DNS filter', 'enabled': True},
        ]
    )
    stored = created(sections)

    assert drifted(stored, sections) is False


def test_a_list_that_moves_kind_ends_up_in_the_other_kind(instance: Instance) -> None:
    stored = created(_lists([{'url': LIST_ONE, 'name': 'one', 'enabled': True}]))

    _ = configured_provider().update(
        'an-id', stored, checked(_lists([], [{'url': LIST_ONE, 'name': 'one', 'enabled': True}]))
    )

    assert [each['url'] for each in instance.whitelist_filters] == [LIST_ONE]
    assert LIST_ONE not in [each['url'] for each in instance.filters]


# --------------------------------------------------------------------------
# The persistent clients.


def _clients(*declared_clients: dict[str, Any]) -> dict[str, Any]:
    return {**DECLARED, 'clients': list(declared_clients)}


def test_a_client_update_carries_every_field(instance: Instance) -> None:
    """The instance rebuilds a client from the body alone, so a field left out turns its flag false."""
    stored = created()
    instance.requests.clear()

    _ = configured_provider().update('an-id', stored, checked(_clients({**PS4, 'filtering_enabled': False})))

    (sent,) = [body for _method, path, body in instance.requests if path == 'clients/update']
    assert set(sent['data']) == set(PS4)
    assert instance.clients[0]['ignore_querylog'] is True
    assert instance.clients[0]['filtering_enabled'] is False


def test_the_stored_uid_whois_data_runtime_clients_and_the_order_of_identifiers_are_not_drift(
    instance: Instance,
) -> None:
    """The instance reports identifiers grouped by kind and sorted within each; a declaration in another order holds."""
    sections = _clients({**PS4, 'ids': ['aa:bb:cc:00:00:02', '192.168.1.20', 'aa:bb:cc:00:00:01', '192.168.1.10']})
    stored = created(sections)
    uid = instance.clients[0]['uid']

    assert instance.clients[0]['ids'] == ['192.168.1.10', '192.168.1.20', 'aa:bb:cc:00:00:01', 'aa:bb:cc:00:00:02']
    assert drifted(stored, sections) is False
    assert instance.clients[0]['uid'] == uid


def test_an_undeclared_client_is_deleted_before_a_declared_one_taking_its_id_is_added(instance: Instance) -> None:
    stored = created()

    _ = configured_provider().update('an-id', stored, checked(_clients({**PS4, 'name': 'PlayStation'})))

    assert [each['name'] for each in instance.clients] == ['PlayStation']
    assert written(instance)[-2:] == ['clients/delete', 'clients/add']


def test_a_changed_client_identifier_is_drift_and_is_written(instance: Instance) -> None:
    stored = created()
    instance.clients[0]['ids'] = ['aa:bb:cc:00:00:09']

    assert drifted(stored) is True

    sections = _clients({**PS4, 'ids': ['aa:bb:cc:00:00:03']})
    instance.requests.clear()
    _ = configured_provider().update('an-id', stored, checked(sections))

    assert written(instance) == ['clients/update']
    assert instance.clients[0]['ids'] == ['aa:bb:cc:00:00:03']


def test_an_identifier_moving_to_a_client_declared_first_converges(instance: Instance) -> None:
    """The client giving the identifier up is written first, or the instance refuses the other client's update."""
    giver = {**PS4, 'name': 'giver', 'ids': ['192.168.1.10', '192.168.1.11']}
    taker = {**PS4, 'name': 'taker', 'ids': ['192.168.1.12']}
    stored = created(_clients(giver, taker))
    instance.requests.clear()

    _ = configured_provider().update(
        'an-id',
        stored,
        checked(_clients({**taker, 'ids': ['192.168.1.11', '192.168.1.12']}, {**giver, 'ids': ['192.168.1.10']})),
    )

    assert written(instance) == ['clients/update', 'clients/update']
    assert {each['name']: each['ids'] for each in instance.clients} == {
        'giver': ['192.168.1.10'],
        'taker': ['192.168.1.11', '192.168.1.12'],
    }


# --------------------------------------------------------------------------
# First run, and the classification.


def test_a_first_run_instance_is_set_up_with_the_declared_listen_and_the_login_then_converged(
    first_run: Instance,
) -> None:
    """One create: the setup configures the instance, and the same converge then writes every section."""
    stored = created()

    (sent,) = [body for _method, path, body in first_run.requests if path == 'install/configure']
    assert sent == {**LISTEN, 'username': USERNAME, 'password': PASSWORD}
    assert [call.auth for call in first_run.calls if call.path == 'install/configure'] == [None]
    assert first_run.accounts == [(USERNAME, PASSWORD)]
    assert first_run.web == ('0.0.0.0', API_PORT)
    assert drifted(stored) is False


@pytest.mark.parametrize('password', ['pässwörd-123', '八个字符的密码呀'], ids=['latin', 'cjk'])
def test_a_non_ascii_login_the_setup_configures_then_authenticates(password: str, first_run: Instance) -> None:
    """`configure` stores the login as the UTF-8 of its JSON, so every later request has to send that."""
    _ = configured_provider(password).create(checked(password=password))

    assert first_run.accounts == [(USERNAME, password)]
    assert {call.auth for call in first_run.credentialed()} == {(USERNAME, password)}
    assert first_run.failures == 0


def test_a_configure_answering_500_is_not_retried(first_run: Instance) -> None:
    """The instance is half-applied: it refuses every later configure, so a retry would only bury the reason."""
    first_run.writable = False

    with pytest.raises(RuntimeError, match="500: Couldn't write config"):
        _ = created()

    assert written(first_run) == ['install/configure']


def test_a_refused_configure_raises_with_the_instances_reason_and_leaves_first_run(first_run: Instance) -> None:
    elsewhere = {**LISTEN, 'web': {'ip': '10.0.5.99', 'port': API_PORT}}
    news = configured_provider().check({}, declared(endpoint='http://10.0.5.99:80', listen=elsewhere)).inputs

    with pytest.raises(RuntimeError, match=r'400: checking address 10\.0\.5\.99:80'):
        _ = configured_provider().create(news)

    assert first_run.wizard == SETUP_PORT
    assert first_run.accounts == []
    assert written(first_run) == ['install/configure']


def test_the_setup_waits_out_the_rebind_on_the_clock_its_sleeps_advance(
    first_run: Instance, unhurried: SimulatedClock
) -> None:
    """A refused connection after `configure` is the web server not rebound yet, and is tried again."""
    first_run.rebinding = 2

    _ = created()

    assert unhurried.slept == [configuration.POLL_INTERVAL] * 2
    polls = [call for call in first_run.calls if call.path == 'status' and call.auth is not None]
    assert len(polls) == 3


def test_the_setup_says_what_it_does_and_what_it_waits_on(first_run: Instance, monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the engine's diagnostics, which `pulumi` draws as the run goes, never the `logging` module's.

    A dynamic provider's process configures no `logging`, so its `info` lines
    reach nobody.
    """
    said: list[str] = []
    monkeypatch.setattr(configuration.pulumi.log, 'info', _recorder(said))
    first_run.rebinding = 2

    _ = created()

    configuring, waiting, *between, answered, reading = said[:6]
    assert 'configuring' in configuring and INSTANCE in configuring, said
    assert 'waiting for' in waiting and f'{configuration.REBIND_TIMEOUT}s' in waiting, said
    assert len(between) == 2, said
    assert all(text.startswith('not yet: ') for text in between), said
    assert 'configured' in answered and INSTANCE in answered, said
    assert 'reading' in reading and INSTANCE in reading, said


def test_the_setup_never_retries_an_answer_to_the_login(first_run: Instance) -> None:
    """An answer is final, because every refused login counts toward the instance's limiter."""
    first_run.refusing = {'status'}

    with pytest.raises(RuntimeError, match=f'{ENDPOINT}/control/status .* {REFUSED}'):
        _ = created()

    assert [call.path for call in first_run.credentialed()] == ['status']


def test_nothing_is_sent_to_the_setup_port_while_the_api_port_answers(instance: Instance) -> None:
    stored = created()
    _ = configured_provider().read('an-id', stored)

    assert SETUP_PORT not in {call.port for call in instance.calls}


@pytest.mark.parametrize('setup_port', ['refused', 'dropped'])
def test_an_instance_down_on_both_ports_raises(setup_port: str, instance: Instance) -> None:
    """A dropped setup port is what a caller that reaches the API's port alone, CI's, meets on a first-run instance."""
    instance.web = None
    if setup_port == 'dropped':
        instance.wizard, instance.dropped = SETUP_PORT, {SETUP_PORT}
    provider = configured_provider()
    stored = checked()

    with pytest.raises(RuntimeError, match=f'{ENDPOINT}.*{SETUP_ENDPOINT}'):
        _ = provider.read('an-id', stored)
    with pytest.raises(RuntimeError, match=f'{ENDPOINT}.*{SETUP_ENDPOINT}'):
        _ = provider.create(stored)
    assert instance.credentialed() == []


def test_a_first_run_instance_reads_as_gone(first_run: Instance) -> None:
    """It holds no configuration at all, so a refreshing run drops the resource and creates it again."""
    result = configured_provider().read('an-id', checked())

    assert result.id is None
    assert result.outs == {}
    assert first_run.credentialed() == []


def test_an_instance_with_no_account_raises(instance: Instance) -> None:
    """Every path answers it without credentials, so anyone who reaches it can configure it."""
    instance.accounts = []

    with pytest.raises(RuntimeError, match=ENDPOINT):
        _ = configured_provider().read('an-id', checked())
    assert instance.credentialed() == []


def test_a_redirect_is_a_refusal_naming_where_it_points(first_run: Instance) -> None:
    """A first-run instance redirects every path but its install routes, and following them ends nowhere useful."""
    stored = {'instance': INSTANCE, 'endpoint': SETUP_ENDPOINT, 'setup_endpoint': SETUP_ENDPOINT}

    with pytest.raises(RuntimeError, match=r'answered 302 to /control/install\.html'):
        _ = configured_provider().read('an-id', stored)
    assert first_run.credentialed() == []


def test_a_redirect_answering_a_credentialed_request_is_a_refusal(first_run: Instance) -> None:
    with pytest.raises(RuntimeError, match=r'GET /control/status answered 302 to /control/install\.html'):
        _ = api.Api(SETUP_ENDPOINT, USERNAME, PASSWORD).get('status')


# --------------------------------------------------------------------------
# Through the engine.


@pytest.mark.asyncio
async def test_the_resource_declares_through_the_engine_and_resolves_its_outputs() -> None:
    """The SDK holds a resolved output to its annotation, and refuses a dict where the class says a `TypedDict`."""
    _ = await run_with(Recorder(), stack='dns')
    async with declaring():
        resource = adguard.AdGuardConfiguration(
            'alice-configuration',
            instance=INSTANCE,
            endpoint=ENDPOINT,
            setup_endpoint=SETUP_ENDPOINT,
            listen=cast('adguard.Listen', LISTEN),
            configuration=cast('adguard.Configuration', DECLARED),
        )

    assert await resource.instance.future() == INSTANCE
    assert await resource.endpoint.future() == ENDPOINT
