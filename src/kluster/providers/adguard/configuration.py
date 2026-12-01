"""`AdGuardConfiguration`: one instance's whole configuration, as one resource.

**The resource is one instance.** Its inputs are where this run reaches the
instance -- `endpoint` for its API, `setup_endpoint` for its first-run wizard
-- the addresses its first run binds (`listen`), and every section of its
configuration, each a top-level property in the API's own shape and names
(`Configuration`). The resource declares two sections itself: the rewrite
list's rows, none, and its switch, off (`user_rules`).

**A section is read, compared and written in one normal form** (`SECTIONS`).
`check` returns the declaration in it, `read` reports the instance in it, and
`diff` compares the two. Each section module holds its sections' reads, normal
forms and writes; this module holds the table that puts them in order, and the
lifecycle around them:

-   **`check`** calls no instance. It stamps `session` and `provider_version`
    through `kluster.providers.configured`, returns the declaration in normal
    form, and refuses only what the operation would take and then leave wrong
    (`_refusals`): what the instance would take and then mishandle, what would
    leave a first run with an instance this resource cannot reach, and what this
    provider's own write or record would not carry to the instance -- a moved
    `listen`, a repeated list URL or client name. A value the instance refuses
    itself is refused at the write, with the instance's own reason.
-   **`diff`** calls no instance. A value still unknown answers unknown; a
    changed `instance` is a replacement; otherwise it compares every section,
    `listen`, the addresses and the stamps.
-   **`read`** classifies the instance (`api.classify`). An instance in first
    run holds no configuration at all, so the resource is reported gone, and
    the run that refreshes creates it again. A configured one is read, every
    section, as the outputs and as the inputs, so a refreshing preview renders
    a hand edit as a property diff against the program; `listen` and the
    addresses come from the stored bag, since the instance reports its
    interfaces rather than the address it binds. Any other verdict raises.
-   **`create` and `update` converge** (`_converge`): classify the instance,
    run its first-run setup if it is in first run, read every section, and
    write each section that differs from what was read, in `SECTIONS`' order,
    saying so before each write. An instance that already holds the
    declaration is adopted with nothing written, and an update repairs a hand
    edit in a section its diff did not name, since it compares against the
    instance rather than against state.
-   **`delete`** is the base class's, which calls nothing: an instance's
    settings have no absent state to restore, and a replacement deletes after
    it creates, so a delete that emptied anything would undo the create before
    it.

**The first-run setup** (`_set_up`). An instance that starts with no
configuration file answers no DNS, serves its setup wizard alone, at
`setup_endpoint`, and holds no account. `POST /control/install/configure` is
what leaves first run, and the only endpoint that makes an account: it adds the
one account, starts the DNS server, writes the file, and only then moves the
web server to `listen.web`. So the setup sends `listen` and the login, as JSON
with no credentials, then waits until `endpoint` answers the login. A `500`
comes after the account was added: the instance is **half-applied**, its DNS
server answering on its defaults with no account and its wizard still up,
refusing every later `configure` until its machine restarts, so it raises
saying so and is never retried. A refusal (`400`, `422`) raises with the
instance's reason. The classification cannot tell a half-applied instance from
one in first run, since both refuse the API and answer on the setup port, so
the message for a refusal names both. Once the file exists the install routes
are gone, so nothing changes an account or a listen address afterwards, and an
instance returns to first run only by starting with its file moved aside -- a
reset. That is why `check` refuses a changed `listen`, and why a rotated login
is refused at the converge's classification: both are resets.

**The id is the instance**, `<instance>|configuration`, never the endpoint:
re-addressing an instance is an update that writes nothing.
"""

from __future__ import annotations

import functools
import ipaddress
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, TypedDict, cast, final
from urllib.parse import urlsplit

import pulumi
import pulumi.dynamic as dynamic

from kluster.providers.adguard import clients, dns_server, filter_lists, filtering, log_settings, user_rules
from kluster.providers.adguard.api import UNANSWERED, Api, Unusable, Verdict, classify, described
from kluster.providers.adguard.clients import Client
from kluster.providers.adguard.dns_server import AccessLists, DnsSettings
from kluster.providers.adguard.filter_lists import FilterList
from kluster.providers.adguard.filtering import BlockedServices, FilteringSwitch, SafeSearch, Switch
from kluster.providers.adguard.log_settings import QueryLogConfig, StatsConfig
from kluster.providers.configured import STAMPS, ConfiguredProvider, declared_change, is_unknown

__all__ = (
    'ENDPOINT',
    'INSTANCE',
    'LISTEN',
    'PASSWORD_CONFIG',
    'POLL_INTERVAL',
    'PROPERTIES',
    'REBIND_TIMEOUT',
    'RECORDED',
    'SECTIONS',
    'SETUP_ENDPOINT',
    'USERNAME_CONFIG',
    'VERSION',
    'AdGuardConfiguration',
    'AdGuardConfigurationProvider',
    'Address',
    'Configuration',
    'HalfApplied',
    'Listen',
    'Section',
    'SetupRefused',
    'normal',
    'read_instance',
    'unknown_anywhere',
)

#: The stack-configuration keys the admin login is read from (`configured`).
#: Both halves, because an admin login is a pair.
USERNAME_CONFIG = 'adguardUsername'
PASSWORD_CONFIG = 'adguardPassword'

#: The caller's name for the instance. It identifies the resource, so a change
#: is a replacement.
INSTANCE = 'instance'

#: Where this run reaches the instance's administration API. A change is an
#: update that writes nothing: the same instance, re-addressed.
ENDPOINT = 'endpoint'

#: Where this run reaches the instance's setup wizard, which answers only in
#: first run. Recorded like `endpoint`.
SETUP_ENDPOINT = 'setup_endpoint'

#: The addresses `configure` binds the web server and the DNS server to.
LISTEN = 'listen'

#: This package's version, bumped by hand when an operation's behavior changes
#: (`configured`).
VERSION = '1'

#: The inputs the resource records and never writes: a read carries them over
#: from the stored bag.
RECORDED = (INSTANCE, ENDPOINT, SETUP_ENDPOINT, LISTEN, *STAMPS)

#: How long the instance has, after `configure` answered, to answer the login
#: at `endpoint`. A stop-loss: the instance rebinds within milliseconds.
REBIND_TIMEOUT = 30

#: The pause between two attempts to reach `endpoint` after `configure`.
POLL_INTERVAL = 0.5


class Address(TypedDict):
    ip: str
    port: int


class Listen(TypedDict):
    """`configure`'s own shape: where the web server and the DNS server listen."""

    web: Address
    dns: Address


class Configuration(TypedDict):
    """Everything one instance is configured with, each section in the shape its endpoints take."""

    #: The whole custom-rule list, in order.
    rules: Sequence[str]
    dns: DnsSettings
    access: AccessLists
    filtering: FilteringSwitch
    safebrowsing: Switch
    parental: Switch
    safe_search: SafeSearch
    blocked_services: BlockedServices
    #: The block lists.
    filters: Sequence[FilterList]
    #: The allow lists.
    whitelist_filters: Sequence[FilterList]
    #: The persistent clients.
    clients: Sequence[Client]
    querylog: QueryLogConfig
    stats: StatsConfig


class Section(NamedTuple):
    """What one write brings the instance to: the properties it holds, and the write."""

    #: Each property it holds, with its normal form.
    normal: Mapping[str, Callable[[Any], Any]]
    #: Brings those properties to the declaration, handed the declaration and
    #: what was read, each whole and in normal form.
    write: Callable[[Api, Mapping[str, Any], Mapping[str, Any]], None]


#: Every section, in the order a converge writes them. The rule list comes last,
#: so a rewrite row that refuses it leaves every other section converged.
SECTIONS: tuple[Section, ...] = (
    Section({dns_server.DNS: dns_server.dns}, dns_server.write_dns),
    Section({dns_server.ACCESS: dns_server.access}, dns_server.write_access),
    Section({filtering.FILTERING: filtering.switch}, filtering.write_switch),
    Section(
        {filtering.SAFEBROWSING: filtering.toggle},
        functools.partial(filtering.write_toggle, section=filtering.SAFEBROWSING),
    ),
    Section(
        {filtering.PARENTAL: filtering.toggle}, functools.partial(filtering.write_toggle, section=filtering.PARENTAL)
    ),
    Section({filtering.SAFE_SEARCH: filtering.safe_search}, filtering.write_safe_search),
    Section({filtering.BLOCKED_SERVICES: filtering.blocked_services}, filtering.write_blocked_services),
    Section({filter_lists.BLOCK: filter_lists.lists, filter_lists.ALLOW: filter_lists.lists}, filter_lists.write),
    Section({clients.CLIENTS: clients.clients}, clients.write),
    Section({log_settings.QUERYLOG: log_settings.querylog}, log_settings.write_querylog),
    Section({log_settings.STATS: log_settings.stats}, log_settings.write_stats),
    Section({user_rules.REWRITES_ENABLED: user_rules.switch}, user_rules.write_switch),
    Section({user_rules.RULES: user_rules.rules, user_rules.REWRITES: user_rules.rows}, user_rules.write_rules),
)

#: Every property a section holds.
PROPERTIES = tuple(prop for section in SECTIONS for prop in section.normal)


class SetupRefused(RuntimeError):
    """The instance refused `configure`: one in first run applied nothing, a half-applied one needs a restart."""


class HalfApplied(RuntimeError):
    """`configure` failed after adding the account: the instance refuses every `configure` until a restart."""


def normal(props: Mapping[str, Any]) -> dict[str, Any]:
    """Every section of `props`, declared or read, in its normal form."""
    return {prop: form(props.get(prop)) for section in SECTIONS for prop, form in section.normal.items()}


def read_instance(api: Api) -> dict[str, Any]:
    """Every section the instance holds, in normal form.

    Several sections come out of one endpoint, so each endpoint is asked once.
    """
    get = functools.cache(api.get)
    answered = {
        **dns_server.read(get),
        **filtering.read(get),
        **filter_lists.read(get),
        **clients.read(get),
        **log_settings.read(get),
        **user_rules.read(get),
    }
    return normal(answered)


def unknown_anywhere(value: Any) -> bool:
    """Whether `value` holds a preview placeholder at any depth."""
    if is_unknown(value):
        return True
    if isinstance(value, Mapping):
        return any(unknown_anywhere(item) for item in value.values())  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, Sequence) and not isinstance(value, str):
        return any(unknown_anywhere(item) for item in value)  # pyright: ignore[reportUnknownVariableType]
    return False


def _listen(value: Any) -> dict[str, dict[str, Any]]:
    """`listen` as `configure` takes it, every port an integer."""
    held = cast('Mapping[str, Mapping[str, Any]]', value or {})
    return {
        part: {'ip': str(held.get(part, {}).get('ip')), 'port': int(held.get(part, {}).get('port') or 0)}
        for part in ('dns', 'web')
    }


def _gone() -> dynamic.ReadResult:
    """What `read` returns for an instance that holds no configuration.

    Dropping the identifier is how the engine learns the resource is gone. The
    outputs are an empty bag rather than `None`, and a fresh one each time,
    because the dynamic-provider host writes its own bookkeeping key into
    whatever bag it is handed.
    """
    return dynamic.ReadResult(id_=None, outs={})


@final
class AdGuardConfigurationProvider(ConfiguredProvider):
    """One instance's whole configuration, converged on the declaration."""

    username: str
    password: str

    def _read_credential(self, config: dynamic.Config) -> None:
        self.username = str(config.require(USERNAME_CONFIG))
        self.password = str(config.require(PASSWORD_CONFIG))

    def _credential(self) -> str:
        """Both halves: moving to another admin account is as much a rotation as a new password."""
        return f'{self.username}:{self.password}'

    def _endpoint(self, props: Mapping[str, Any]) -> str:
        return str(props[ENDPOINT]).rstrip('/')

    def _version(self) -> str:
        return VERSION

    def check(self, olds: dict[str, Any], news: dict[str, Any]) -> dynamic.CheckResult:
        failures = self._refusals(olds, news)
        # A refused or still unknown section is left as declared: the refusal
        # names it as the caller wrote it, and an unknown has no form.
        if failures or unknown_anywhere({prop: news.get(prop) for prop in PROPERTIES}):
            return self._stamp(news, failures)
        return self._stamp({**news, **normal(news)}, [])

    def _refusals(self, olds: Mapping[str, Any], news: Mapping[str, Any]) -> list[dynamic.CheckFailure]:
        """What the operation would take and then leave wrong.

        Each is a value the instance does not refuse itself (v0.107.79:
        `home/controlinstall.go`, `home/authhttp.go`, `filtering/http.go`),
        or one this provider's own write would not carry to it.
        """
        failures: list[dynamic.CheckFailure] = []
        if ':' in self.username:
            # Basic authentication ends the username at its first colon, so
            # configure would make an account no request can name.
            failures.append(
                dynamic.CheckFailure(
                    USERNAME_CONFIG, f'{USERNAME_CONFIG} holds a colon, which basic authentication cannot carry'
                )
            )
        rules = news.get(user_rules.RULES)
        if not unknown_anywhere(rules):
            for index, rule in enumerate(cast('Sequence[str]', rules or [])):
                if '\n' in rule or '\r' in rule:
                    # The instance stores the element, and its filter engine
                    # reads the list as lines: one element would answer as two
                    # rules and read back as one.
                    failures.append(
                        dynamic.CheckFailure(user_rules.RULES, f'rule {index} holds a line break: {rule!r}')
                    )
        failures += _repeats(news, filter_lists.BLOCK, filter_lists.ALLOW, key='url')
        failures += _repeats(news, clients.CLIENTS, key='name')
        listen, endpoint = news.get(LISTEN), news.get(ENDPOINT)
        if unknown_anywhere(listen):
            return failures
        declared = _listen(listen)
        if declared['web']['port'] == declared['dns']['port']:
            # configure checks each port free on its own, then binds DNS
            # there and moves the web server onto it, which fails.
            failures.append(dynamic.CheckFailure(LISTEN, 'listen.web and listen.dns are on one port'))
        if not is_unknown(endpoint):
            failures += _reaches_web(str(endpoint), declared['web'])
        if LISTEN in olds and not unknown_anywhere(olds[LISTEN]) and _listen(olds[LISTEN]) != declared:
            failures.append(
                dynamic.CheckFailure(
                    LISTEN,
                    f"listen moved from {_listen(olds[LISTEN])} to {declared}. Only an instance's first run sets "
                    'it: reset the instance (move its AdGuardHome.yaml aside and restart its machine), then run '
                    'again with --refresh.',
                )
            )
        return failures

    def diff(self, _id: str, olds: dict[str, Any], news: dict[str, Any]) -> dynamic.DiffResult:
        replaces = [INSTANCE] if not is_unknown(news.get(INSTANCE)) and olds.get(INSTANCE) != news.get(INSTANCE) else []
        if unknown_anywhere(news):
            return dynamic.DiffResult(changes=None, replaces=replaces, delete_before_replace=False)
        changed = declared_change(olds, news, (*RECORDED, *PROPERTIES))
        return dynamic.DiffResult(changes=changed, replaces=replaces, delete_before_replace=False)

    def read(self, id_: str, props: dict[str, Any]) -> dynamic.ReadResult:
        if self._classify(props) is Verdict.FIRST_RUN:
            return _gone()
        live = read_instance(self._api(props))
        carried = {key: props[key] for key in RECORDED if key in props}
        # Two bags, because the provider host writes its own key into each.
        return dynamic.ReadResult(id_=id_, outs={**carried, **live}, inputs={**carried, **live})

    def create(self, props: dict[str, Any]) -> dynamic.CreateResult:
        self._converge(props)
        # The checked inputs go back out as the outputs, stamps included, so
        # the stored bag records the login that wrote the instance.
        return dynamic.CreateResult(id_=f'{props[INSTANCE]}|configuration', outs=props)

    def update(self, _id: str, _olds: dict[str, Any], news: dict[str, Any]) -> dynamic.UpdateResult:
        self._converge(news)
        # The outs replace the stored output bag (framework/pulumi.md §5.3 E9).
        return dynamic.UpdateResult(outs=news)

    def _classify(self, props: Mapping[str, Any]) -> Verdict:
        """The instance a property bag names, classified for the configured login; raises where it is unusable."""
        return classify(self._endpoint(props), str(props[SETUP_ENDPOINT]), self.username, self.password)

    def _api(self, props: Mapping[str, Any]) -> Api:
        """The instance a property bag names, opened with the configured login."""
        return Api(self._endpoint(props), self.username, self.password)

    def _converge(self, props: Mapping[str, Any]) -> None:
        """Bring the instance to `props`, the checked declaration: set up if it is in first run, then each section that differs."""
        instance = props[INSTANCE]
        if self._classify(props) is Verdict.FIRST_RUN:
            self._set_up(props)
        api = self._api(props)
        pulumi.log.info(f'reading the configuration {instance} holds')
        held = read_instance(api)
        for section in SECTIONS:
            if differs := [prop for prop in section.normal if props[prop] != held[prop]]:
                pulumi.log.info(f'writing {", ".join(differs)} on {instance}')
                section.write(api, props, held)

    def _set_up(self, props: Mapping[str, Any]) -> None:
        """Configure an instance in first run with `listen` and the login, and wait until `endpoint` answers it."""
        instance, setup = props[INSTANCE], str(props[SETUP_ENDPOINT]).rstrip('/')
        listen = _listen(props[LISTEN])
        pulumi.log.info(f'configuring {instance} through its first-run setup at {setup}, listening on {listen}')
        body = {**listen, 'username': self.username, 'password': self.password}
        response = Api(setup).answer('POST', 'install/configure', body)
        if response.status_code in (400, 422):
            raise SetupRefused(
                f'{instance}: POST {setup}/control/install/configure answered {described(response)}. An instance '
                'in first run that refuses configure has applied nothing. One whose earlier configure answered 500 '
                'is half-applied instead: it answers DNS on its defaults with no account, and refuses every '
                'configure, with "address already in use", until its machine restarts. If an earlier run reported '
                'that 500, restart the machine or container that runs the instance, then run again.'
            )
        if response.status_code == 500:
            raise HalfApplied(
                f'{instance}: POST {setup}/control/install/configure answered {described(response)}. The '
                'instance added the account and started its DNS server before it failed, so it is half-applied: '
                'it refuses every configure until its machine restarts, and comes back in first run. Restart the '
                'machine or container that runs the instance, then run again.'
            )
        if response.status_code != 200:
            raise SetupRefused(f'{instance}: POST {setup}/control/install/configure answered {described(response)}')
        self._await_login(props)
        pulumi.log.info(f'{instance} answers the login at {self._endpoint(props)}: configured')

    def _await_login(self, props: Mapping[str, Any]) -> None:
        """Wait until `endpoint` answers the login, which it does once the instance has moved its web server there.

        Only a connection that produced no answer is retried. Any answer is
        final, `401` above all, since every refused login counts toward the
        instance's limiter.
        """
        endpoint = self._endpoint(props)
        pulumi.log.info(
            f'waiting for {endpoint} to answer the login: the instance moves its web server there after it answers '
            f'configure, usually within milliseconds; giving up after {REBIND_TIMEOUT}s'
        )
        session = self._api(props)
        deadline = time.monotonic() + REBIND_TIMEOUT
        while True:
            try:
                answered = session.answer('GET', 'status')
            except UNANSWERED as exc:
                if time.monotonic() + POLL_INTERVAL > deadline:
                    raise Unusable(
                        f'{props[INSTANCE]} took its configure but {endpoint} did not answer within '
                        f'{REBIND_TIMEOUT}s; last: {exc}'
                    ) from exc
                pulumi.log.info(f'not yet: {exc}')
                time.sleep(POLL_INTERVAL)
                continue
            if answered.status_code != 200:
                raise Unusable(
                    f'{props[INSTANCE]} took its configure, but GET {endpoint}/control/status with the login '
                    f'answered {described(answered)}'
                )
            return


def _repeats(news: Mapping[str, Any], *sections: str, key: str) -> list[dynamic.CheckFailure]:
    """A failure for each `key` that occurs more than once across `sections`.

    The write reconciles these sections as one set keyed by `key`, so a repeat
    would be dropped before any request carried it, and the instance would
    never hold what the declaration says.
    """
    declared = [news.get(section) for section in sections]
    if unknown_anywhere(declared):
        return []
    seen: set[str] = set()
    failures: list[dynamic.CheckFailure] = []
    for section, entries in zip(sections, declared, strict=True):
        for entry in cast('Sequence[Mapping[str, Any]]', entries or []):
            if (value := str(entry.get(key))) in seen:
                failures.append(
                    dynamic.CheckFailure(section, f'{key} {value} is declared more than once in {", ".join(sections)}')
                )
            seen.add(value)
    return failures


def _reaches_web(endpoint: str, web: Mapping[str, Any]) -> list[dynamic.CheckFailure]:
    """A failure for each way `endpoint` is not where `configure` puts the web server."""
    failures: list[dynamic.CheckFailure] = []
    parts = urlsplit(endpoint)
    try:
        port = parts.port or {'http': 80, 'https': 443}.get(parts.scheme)
    except ValueError:
        port = None
    if port != web['port']:
        failures.append(dynamic.CheckFailure(ENDPOINT, f'endpoint {endpoint} is not on listen.web.port {web["port"]}'))
    try:
        bound = ipaddress.ip_address(web['ip'])
    except ValueError:
        # Not an address: configure refuses it with its own reason.
        return failures
    if bound.is_unspecified:
        return failures
    try:
        same = ipaddress.ip_address(parts.hostname or '') == bound
    except ValueError:
        same = False
    if not same:
        failures.append(dynamic.CheckFailure(ENDPOINT, f'endpoint {endpoint} is not on listen.web.ip {bound}'))
    return failures


@final
class AdGuardConfiguration(dynamic.Resource, module='adguard', name='AdGuardConfiguration'):
    """One instance's whole configuration, set up from first run where it has to be."""

    instance: pulumi.Output[str]
    endpoint: pulumi.Output[str]

    def __init__(
        self,
        name: str,
        *,
        instance: pulumi.Input[str],
        endpoint: pulumi.Input[str],
        setup_endpoint: pulumi.Input[str],
        listen: pulumi.Input[Listen],
        configuration: Configuration,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        """Declare that `instance` holds exactly `configuration`, its rewrite list empty and off.

        `instance` is which resolver this is and never moves; `endpoint` and
        `setup_endpoint` are where this run finds its API and its setup, and
        may. `listen` is where its first run binds it, which `endpoint` has to
        be on. The login is not a property: it is read in `configure`.
        """
        super().__init__(
            AdGuardConfigurationProvider(),
            name,
            {
                INSTANCE: instance,
                ENDPOINT: endpoint,
                SETUP_ENDPOINT: setup_endpoint,
                LISTEN: listen,
                **configuration,
                user_rules.REWRITES_ENABLED: False,
                user_rules.REWRITES: [],
            },
            opts,
        )
