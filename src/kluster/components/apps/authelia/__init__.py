"""The portal: Authelia, its sessions' Redis, and the authentication canary with its target (rfc-008 §5.2).

Authelia is two things to the installation. It is the OpenID Connect provider
every client of `conventions.sso.CLIENTS` and every connector of
`conventions.sso.CONNECTORS` signs in through, and it is the
portal the gate asks (`kluster.components.apps.exposure.PORTAL`): the ExternalAuth filter on a
gated route asks one of its `ExtAuthz` endpoints before the request goes on.
This component serves what `PORTAL` names -- its namespace, the Service and
port, and each form's endpoint, whose name is the last element of the form's
path (`gate_endpoints`) -- the `ReferenceGrant` that lets a gated route in
another namespace name that Service (declarative/cluster-infra.md §2), and
the allow that admits the gate's checks to the server's port from every node
(`kluster.components.apps.exposure.check_allow`). That port serves nothing the
portal's own route does not publish to the internet already.

**The namespace is the legacy server's**, `serving-system`, because the
ported ciphertexts open there alone (rfc-008 §4.6): `SECRETS`, the server's
own secrets, and `CONFIG_SECRETS`, the OpenID Connect provider's key and each
client's identifier and secret, both ported as they are; the storage
encryption key, `conventions.sealed.AUTHELIA_STORAGE_KEY`, sealed strict from
the escrow and read from a Secret of its own; and the connectors' values,
`conventions.sealed.CONNECTOR_SECRETS`, in one of their own too. The secret of
a client whose row says so (`conventions.sso.Client.drawn`) is drawn here
instead, and nothing of it is sealed: the component hands the application the
secret (`Authelia.client_secrets`) and the server its `bcrypt` digest, in a
Secret of its own. The server reads its own secrets
as `AUTHELIA_<key>_FILE` variables naming a mounted file each, and the
provider's through its configuration's `secret` template function, which
reads a mounted file the same way: the configuration, a ConfigMap, holds no
secret.

**The configuration is rendered from the component**
(`templates/configuration.yml.j2`): every client of the census with its
authorization policy, named after it, which denies whoever none of its grants
holds (`default_policy: deny`, since Authelia's own default is `two_factor`),
and its claims policy where it reads claims from the ID token; the
access-control rules, denying by default, one for each gated row of the
census (`access_rules`) and the canary's; and the notifier, plain SMTP to the
relay (`kluster.components.apps.exim`), whose admission of a sender is the label
the server's pods carry, `conventions.MAIL_SENDER_LABEL`.

**A connector is a client whose token another server here checks**
(declarative/workloads.md §4, "Resource server"). Each is rendered from its row
of the census, and how long its tokens last is `CONNECTOR_ACCESS_TOKEN` and
`CONNECTOR_REFRESH_TOKEN`. The policy is read at authorization alone: a refresh
token outlives a change of the groups or the password of the account that
signed in, and is refused while that account is disabled or gone
(threat-model.md §2.10). The server reads the values of `CONNECTOR_SECRETS` at its start, so a
secret drawn again reaches it by the restart the changed Secret makes.

**What the gate does not guard is held here** (`Portal`):

-   An access rule admits a subject, a group or a user, with a factor, and
    nothing else (`Admission`): no rule admits a subject the portal has not
    signed in, so no answer of the portal's lets a client's own identity
    headers through to an application that trusts them, since Authelia sets
    them only for a signed-in subject.
-   No rule and no grant names a network, and regulation counts failed
    sign-ins by user alone: the first element of `X-Forwarded-For` the gate
    hands the portal is the client's own word. So a wrong password bars a
    name and never an address: an application whose password is wrong bars
    no other and no person, as long as each has an account of its own,
    whichever address they share. A barred name is refused at the Basic form
    of the gate and at the portal's own sign-in, its right password too, cached
    or not, and a session it signed in before goes on. Whoever knows an
    account's name or its mail address can bar it, from anywhere either of
    those is reached.
-   A wrong password is counted under the account's own name, whichever name
    it was sent under: the account's, or its mail address in any case of its
    letters. That holds at the portal's own sign-in and at the Basic form,
    so three wrong ones bar the account in whatever mixture of the two
    they came (`handleGetBasic` in
    `internal/handlers/handler_authz_authn.go`, at Authelia v4.39.28). A name
    no account has, an account's own in other letters among them, bars
    nobody.
-   A Basic credential the portal verified passes again without a
    verification for `BASIC_CACHE` after it (`scheme_basic_cache_lifespan`),
    on the Basic form of the gate, from a cache in the server's memory. So
    a password changed keeps passing the Basic gate until its entry
    expires, a request with the new password replaces the entry, or the
    server restarts, which empties the cache; a password changed because it
    leaked is dead at that restart (operations.md §10.3). Nothing else waits
    on the cache: the ban check comes before it, a wrong password is never
    cached and is verified and counted by regulation in full, and the users
    file, the user's groups and the access rules are read on every request,
    so a disabled or deleted user, a ban, and a change of groups or rules
    take effect on the next request (`handleGetBasic`, and
    `internal/authentication/cached.go`, at v4.39.28).

**The users and the second factors live on one claim**, the users file and the
SQLite database, `PRECIOUS` and protected: the database's second factors and
OpenID Connect data are encrypted with the storage key, which the escrow
holds. One server owns the database at a time. **The sessions live in a Redis
with no claim**: a restart of it signs everyone in again, which is all it
costs (rfc-008 §4.2).

**The server starts after that Redis** (`kluster.components.apps.startup`):
it pings Redis as it starts, and exits where the ping fails
(`NewProvider` and `StartupCheck` in `internal/session/provider.go`, at
v4.39.28).

**The server does not start without its users file**, so a claim that came
back empty serves nobody. Left to itself, Authelia writes an example file
where it finds none, with one administrator whose password it publishes, and
serves it from its next start (`checkDatabase` in
`internal/authentication/file_user_provider.go`, at v4.39.28). So the
configuration reads the file as Authelia renders it, and an absent one fails
the rendering, ahead of both the database and the example. The file is the
portal's own state, not configuration: a person resets a password through the
portal, which writes it there. The first one of an installation is written by
hand (operations.md §10.3).

**The server has a `/tmp` to write to**, which SQLite needs: it puts what a
statement over many rows cannot keep in memory in a temporary file, and the
statement fails where no directory takes one. A release that changes the
database's schema runs such statements at its first start, and where they
fail the server exits at each start, serving nobody. The root filesystem is
read-only, and the claim is not where SQLite looks. What such a release asks
of whoever applies it is operations.md §10.3.

**The server's own metrics** are served on a listener of their own,
`telemetry.metrics` at `METRICS`' port, plain HTTP with no authentication
(`internal/configuration/schema/telemetry.go` L18-24 at v4.39.28), which
the server's container declares and its Service does not publish, and they
are scraped through `scraped` (`kluster.components.apps.metrics`) for three
alerts, each read in operations.md §10.3. Each counts what happened within
its own window, with no hold, so one event fires it and it resolves a window
after the last:

-   `PortalServerErrors` reads `authelia_request`, which every request the
    server answers counts, by its `code`. Authelia answers most internal
    failures with a `200` or a `401`, so a server error is a panic its
    recovery turns into a `500`, or a `server_error` of the OpenID Connect
    provider, which is a native client's sign-in failing, or a connector's
    refresh for an account that is disabled or gone: neither the canary
    nor the gate sees that, since those clients do not ride the gate.
-   `PortalSignInFailures` reads `authelia_authn`, which counts each first
    factor the portal verified or refused, the gate's Basic checks among
    them except those its cache answered, which record no attempt: more
    failed in one `FIND_TIME` than the `MAX_RETRIES` regulation lets one
    user fail before it bans, which is several accounts failing at once,
    one hammered through its ban, since an attempt made while banned counts
    as a failure, or names tried that no account has, which count too. The
    configuration's `regulation` states both, so the alert and the ban read
    one pair of numbers.
-   `PortalSecondFactorFailed` reads `authelia_authn_second_factor`: a
    second factor is asked only of a session whose password was accepted, so
    a failure is a correct password followed by a wrong second factor.

The sessions' Redis is not scraped: its process stopping or restarting is
a fact about its pod, which the workload family reads off every pod
(operations.md §13).

**The canary** is the standing check that the gate fails closed
(declarative/cluster-infra.md §2), in a namespace of its own,
`CANARY_NAMESPACE`, which the grant names as it names every gated
namespace: its route reaches the portal across namespaces, as a gated route
does. Its target is a static responder behind that route on the portal's
name, whose path `CANARY_PATH` the session form of the gate guards
(`kluster.components.apps.exposure.gate_filter`), and an access rule admits the
administrators alone to it. The route is on `internet-gw` and on `lan-gw`, and
each run of the CronJob `auth-canary` requests that path at both, with no
credential:

-   **From outside**, at the portal's public name. The name's answer is the
    proxy's edge, so the request leaves the cluster and comes back through
    the balancer to a cloud node's Envoy, as a visitor's of a gated route at
    the cluster's front does whichever way the route's name is published, and
    that Envoy's check crosses to the portal at home. So a portal published
    past the proxy is refused. Its name leads to the balancer's own
    addresses, which Cilium answers on the caller's own node
    (cluster/architecture.md §3.2), or to the home site's front. Either way a
    request from home is answered at home, by the worker's Envoy, which
    answers no visitor to the cluster's front.
-   **At home**, under the same name at the `lan` VIP. The worker's Envoy
    answers it, as it answers every client at home, and its check stays on
    the worker.

A run passes where both are refused, by a 401 or a redirect to the portal, and
a request that nothing answers is made again within the run
(`templates/auth-canary.sh`). Its alerts are declared beside it, each read in
operations.md §10.2:

-   The scheduled-job family's rules over `AUTH_CANARY`: a run with a request
    that was not refused fails, and a canary that stops running goes stale.
    Neither says the gate is open, since a run reads a status alone, which the
    portal's own page and the proxy's errors give too.
-   `GateOpen` for the cluster's front and `GateOpenAtHome` for the home's
    (`GATE_RULES`) read the open gate where it happens, at the gateway: each
    fires when any Envoy's router takes a request for the target at its
    Gateway, whatever answers it, and for no run the gate refused, no check
    that failed and no request that never reached the gate. The one request
    the gate lets through rightly is an administrator's, signed in, and they
    fire for that one too. They see only the Envoys vmagent reads from the
    home site: an open gate on a cloud node whose path home is cut goes unseen
    while the cut lasts, and the canary's run fails there.

**The portal keeps working while the uplink is down**, which it declares
(`kluster.components.apps.UPLINK_DOWN`): a client at home signs in through an
outage of the home uplink, so every pod here runs at the home site, the
canary's included, at the held priority and through its node's unreachability.
While the worker is down neither the canary nor its alerts run
(declarative/cluster-infra.md §2). The canary's place there also tells two
faults apart: from home a lost uplink is silence, and from a cloud node it
would be the 403 of a gate whose portal does not answer, which is what the
canary reports. The portal's route has a home side on `lan`, which the
component refuses an exposure without (`conventions.sso.portal_row`): the
`dns` stack rewrites the portal's name to the `lan` VIP for a browser at home,
and an OpenID Connect client's pod dials the name at the same address
(`conventions.sso.issuer`).
Each pod carries CPU and memory limits. The server's claim binds where its pod
is placed, so at home, and the claim's movers run beside it (`storage.claim`); the
server runs in the claim's blockio class.
The server's, Redis's and the curl image's users are stated as numbers
(rfc-008 §10.2). None of the portal's own pods calls the Kubernetes API; the
claim's release Job does (`storage.claim`).
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.components.apps import Backend, declared_constraints, expose, storage
from kluster.components.apps.exim import HOST as SMTP_HOST
from kluster.components.apps.exim import PORT as SMTP_PORT
from kluster.components.apps.exposure import PORTAL, Portal, check_allow, gate_filter
from kluster.components.apps.metrics import Metrics, scraped
from kluster.components.apps.pod import pod
from kluster.components.apps.startup import Store, starts_after
from kluster.components.cilium import InternetPoolMembers
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import (
    COUNT,
    AlertRule,
    RuleGroup,
    chinese,
    rule_group_spec,
    scheduled_job_rules,
)
from kluster.conventions.alert import Citation, Tier
from kluster.conventions.routes import Exposure, Gate, Proxied, Route
from kluster.conventions.schedule import ScheduledJob
from kluster.conventions.sso import Factor
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Constraints,
    Cpu,
    Estimate,
    Measured,
    Memory,
    NodeClass,
    PortedSecret,
    Resources,
    Start,
    application_namespace,
    immutable_config_map,
    restricted_container,
    restricted_pod,
    sealed_value,
)
from kluster.lib.monitoring import readings
from kluster.lib.monitoring.jobs import AUTHELIA_JOB, CILIUM_ENVOY_JOB, SCRAPE_INTERVAL
from kluster.lib.versions import ImagePin
from putils import Component, async_output, resolve

__all__ = (
    'ADMISSIONS',
    'AUTHELIA_USER',
    'AUTH_CANARY',
    'BASIC_CACHE',
    'CANARY_NAMESPACE',
    'CANARY_PATH',
    'CANARY_USER',
    'CONFIGURATION',
    'CONFIG_SECRETS',
    'CONNECTOR_ACCESS_TOKEN',
    'CONNECTOR_REFRESH_TOKEN',
    'DATA',
    'EVENT_WINDOW',
    'FIND_TIME',
    'GATE_RULES',
    'GATE_WINDOW',
    'LABELS',
    'MAX_RETRIES',
    'METRICS',
    'NAME',
    'NAMESPACE',
    'REDIS_USER',
    'SECRETS',
    'AccessRule',
    'Admission',
    'Authelia',
    'Group',
    'User',
    'access_rules',
    'gate_endpoints',
    'gated_routes',
    'portal_configuration',
    'portal_url',
)

#: The application's name: its Deployment and its configuration.
NAME = 'authelia'

#: The namespace the portal is served in, which the ported ciphertexts are
#: sealed to and `conventions.backup.BACKED_NAMESPACES` names.
NAMESPACE = PORTAL.namespace

#: The labels the server's pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The user and group the server runs as, and so the owner of everything on
#: its claim, which the claim's movers read as. The image starts the server
#: as whoever runs it.
AUTHELIA_USER = 1000

#: The legacy Secret of the server's own secrets, ported as it is: each data
#: key reaches the server as `AUTHELIA_<key>_FILE`. The storage key is not
#: among them (`conventions.sealed.AUTHELIA_STORAGE_KEY`).
SECRETS = PortedSecret(
    name='authelia',
    namespace=NAMESPACE,
    keys=(
        'IDENTITY_PROVIDERS_OIDC_HMAC_SECRET',
        'IDENTITY_VALIDATION_RESET_PASSWORD_JWT_SECRET',
        'SESSION_REDIS_PASSWORD',
        'SESSION_SECRET',
    ),
)
_REDIS_PASSWORD = 'SESSION_REDIS_PASSWORD'

#: The OpenID Connect provider's signing key.
_JWKS_KEY = 'OIDC_JWKS_ISSUER_PRIVATE_KEY'


def _client_key(client: conventions.sso.Client, part: str) -> str:
    """The data key of `CONFIG_SECRETS` holding a client's identifier (`ID`) or secret (`SECRET`)."""
    return f'OIDC_CLIENTS_{client.name.upper()}_{part}'


#: The legacy Secret of the provider's key and of the identifier and secret of
#: each client but a `drawn` one, ported as it is, under the keys the legacy
#: configuration read.
CONFIG_SECRETS = PortedSecret(
    name='authelia-config',
    namespace=NAMESPACE,
    keys=(
        _JWKS_KEY,
        *(
            _client_key(client, part)
            for client in conventions.sso.CLIENTS
            if not client.drawn
            for part in ('ID', 'SECRET')
        ),
    ),
)

#: Where each Secret is mounted, a directory of one file per data key.
_SECRETS_DIRECTORY = '/secrets/authelia'
_CONFIG_SECRETS_DIRECTORY = '/secrets/authelia-config'
_CONNECTOR_SECRETS_DIRECTORY = '/secrets/connector-secrets'
_CLIENT_DIGESTS_DIRECTORY = '/secrets/client-digests'
_STORAGE_KEY_DIRECTORY = '/secrets/storage-key'

#: Where the configuration is mounted, and the file it lands under in its
#: ConfigMap.
CONFIGURATION = '/config/configuration.yml'
_CONFIG_FILE = 'configuration.yml'

#: Where the claim is mounted: the users file and the database.
DATA = '/storage'
_USERS = f'{DATA}/users.yaml'
_DATABASE = f'{DATA}/db.sqlite3'

#: The claim's base name, and its size in GiB, which its node's pool reserves
#: whole: the least a claim takes. The users file and the database it holds
#: come to about 2 MB. The database alone grows, by the rows each sign-in
#: adds, which Authelia never deletes.
_CLAIM = 'storage'
_CLAIM_GIB = 1

#: Where SQLite puts the server's temporary files, and the most they may take,
#: past which the kubelet evicts the pod. A migration takes the most, and that
#: of a database of 387 MB takes less than this.
_TMP = '/tmp'
_TMP_SIZE = '256Mi'

#: The Redis that holds the sessions: its name, labels, port, and user and
#: group, the official image's `redis`, by number.
_REDIS = f'{NAME}-redis'
_REDIS_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': _REDIS}
_REDIS_PORT = 6379
REDIS_USER = 999


@dataclass(frozen=True)
class Group:
    """A group of the portal's users, as a subject of an access rule."""

    name: str

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError('a group names no group, so a rule on it would name no subject')


@dataclass(frozen=True)
class User:
    """One of the portal's users, as a subject of an access rule."""

    name: str

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError('a user names no user, so a rule on it would name no subject')


def _subject(subject: Group | User) -> str:
    """A subject as Authelia's configuration spells it."""
    match subject:
        case Group(name):
            return f'group:{name}'
        case User(name):
            return f'user:{name}'


@dataclass(frozen=True)
class Admission:
    """Who passes the gate on some names, and with how many factors.

    It names a subject and never a network, and its policy is a factor: no
    admission lets a subject through that the portal has not signed in, which
    is what keeps a client's own identity headers away from an application
    that trusts them (`kluster.components.apps.exposure.Portal`).
    """

    subject: Group | User
    factor: Factor


#: Whom the portal admits through the gate on each gated row of the census,
#: keyed by the row's host: each row's access rule is its names with the
#: admission of its host (`access_rules`).
ADMISSIONS: Mapping[str, Admission] = MappingProxyType(
    {
        'sync': Admission(Group('users'), Factor.TWO),
        'dav': Admission(User('webdav'), Factor.ONE),
        'spool': Admission(Group('users'), Factor.ONE),
        'library': Admission(Group('library-users'), Factor.ONE),
        'seedwatch': Admission(Group('bt-users'), Factor.TWO),
    }
)


@dataclass(frozen=True)
class AccessRule:
    """One rule of the portal's access control: the names it matches, the paths it is narrowed to, and whom it admits."""

    domains: tuple[str, ...]
    admission: Admission
    resources: tuple[str, ...] = ()
    """The paths the rule is narrowed to, as Authelia's regular expressions;
    every path where empty."""


def gated_routes(exposure: Exposure) -> Iterable[Route]:
    """The routes of `exposure` the gate guards, held by the legacy VPS or not."""
    for row in map(conventions.routes.unwrapped, exposure.routes):
        if isinstance(row, Route) and row.gate is not None:
            yield row


def access_rules(
    exposures: Iterable[Exposure] | None = None, admissions: Mapping[str, Admission] = ADMISSIONS
) -> tuple[AccessRule, ...]:
    """The access rule of each gated row of `exposures`, in their order: the row's host in each of its zones, admitting whom `admissions` keys by that host.

    `exposures` is the census unless given. Refused, naming the hosts, where
    `admissions` keys a host no gated row has, whose rule would guard a name
    the gate does not ask about, or where a gated row's host has no
    admission, on which the portal would deny everyone.
    """
    rows = [
        row
        for exposure in (conventions.routes.EXPOSURES.values() if exposures is None else exposures)
        for row in gated_routes(exposure)
    ]
    hosts = {row.host for row in rows}
    if stray := sorted(admissions.keys() - hosts):
        raise ValueError(
            f'the admissions on {stray} name no gated row, so their rules would guard no name the gate asks about'
        )
    if unadmitted := sorted(hosts - admissions.keys()):
        raise ValueError(f'the gated rows {unadmitted} admit nobody, so the portal would deny everyone on them')
    return tuple(AccessRule(tuple(f'{row.host}.{zone}' for zone in row.zones), admissions[row.host]) for row in rows)


#: Regulation: a user who fails `MAX_RETRIES` sign-ins within `FIND_TIME` is
#: banned for `_BAN_TIME`. These are Authelia's own defaults
#: (`internal/configuration/schema/regulation.go` L20-25 at v4.39.28), stated
#: in the configuration so that `PortalSignInFailures` reads the numbers the
#: ban does.
MAX_RETRIES = 3
FIND_TIME = dt.timedelta(minutes=2)
_BAN_TIME = dt.timedelta(minutes=5)

#: How long the server waits for a request on a connection, its first and each
#: later one, before it closes the connection: longer than the Gateways' Envoy
#: keeps a connection to it that carries no request,
#: `conventions.GATEWAY_UPSTREAM_IDLE_TIMEOUT`, so Envoy closes first
#: (`templates/configuration.yml.j2`, under `server.timeouts`). The margin
#: covers the gap between the two clocks, which start within a round trip of
#: each other, at the connect and the accept and then at the end of each
#: response, and Envoy's close takes half a round trip to arrive.
_REQUEST_WAIT = conventions.GATEWAY_UPSTREAM_IDLE_TIMEOUT + dt.timedelta(seconds=15)

#: How long a Basic credential the portal verified passes again without a
#: verification: what is not guarded while it lasts is the module's
#: docstring, under what the gate does not guard. A Basic client's requests
#: come in bursts, and each verification is an argon2id of the stored hash.
BASIC_CACHE = dt.timedelta(minutes=5)

#: How long an access token of a connector is good for. Its resource server
#: checks it without asking the portal, so this is also how long one already
#: issued works after its connector is cut off. It is Authelia's own default,
#: stated because that bound is relied on (threat-model.md §2.10).
CONNECTOR_ACCESS_TOKEN = dt.timedelta(hours=1)

#: How long a connector may go unused before a person signs it in again: the
#: life of a refresh token, which the portal replaces at each refresh with one
#: that has the whole of it ahead. Authelia's default, an hour and a half, is
#: shorter than the time between two conversations.
CONNECTOR_REFRESH_TOKEN = dt.timedelta(days=30)

#: The window an alert on single events counts over: one event fires it, and
#: it resolves one window after the last.
EVENT_WINDOW = dt.timedelta(minutes=15)

#: The port the server serves its metrics on, Authelia's default, apart from
#: the port its Service publishes.
_METRICS_PORT = 9959

_METRICS_PLAYBOOK = Citation('docs/operations.md', '10.3')

_EVENTS = conventions.duration(EVENT_WINDOW)

#: The server's metrics, the scrape of them and the alerts that read them
#: (the module's docstring, under the server's own metrics).
METRICS = Metrics(
    job=AUTHELIA_JOB,
    pods=LABELS,
    port=_METRICS_PORT,
    alerts=(
        AlertRule(
            alert='PortalServerErrors',
            expr=f'sum(increase(authelia_request{{job="{AUTHELIA_JOB}", code=~"5.."}}[{_EVENTS}])) > 0',
            tier=Tier.ROUTINE,
            subject=None,
            title='登录服务出了服务器错误',
            meaning='登录服务崩溃过，或某个 App 的单点登录失败了，有人可能登不进去。',
            first_step='在图表里看错误码，再看登录服务的日志。',
            reading=f'{chinese(EVENT_WINDOW)}内 {COUNT} 次',
            playbook=_METRICS_PLAYBOOK,
        ),
        AlertRule(
            alert='PortalSignInFailures',
            expr=(
                f'sum(increase(authelia_authn{{job="{AUTHELIA_JOB}", success="false"}}[{conventions.duration(FIND_TIME)}]))'
                f' > {MAX_RETRIES}'
            ),
            tier=Tier.ROUTINE,
            subject=None,
            title='登录失败次数异常',
            meaning=(
                f'{chinese(FIND_TIME)}内失败的登录超过一个用户被封前允许的 {MAX_RETRIES} 次：'
                '有人被锁在外面，或有人在猜密码。'
            ),
            first_step='看登录服务的日志，找出是哪些账号在失败。',
            reading=f'{chinese(FIND_TIME)}内失败 {COUNT} 次，允许 {MAX_RETRIES} 次',
            playbook=_METRICS_PLAYBOOK,
        ),
        AlertRule(
            alert='PortalSecondFactorFailed',
            expr=f'sum(increase(authelia_authn_second_factor{{job="{AUTHELIA_JOB}", success="false"}}[{_EVENTS}])) > 0',
            tier=Tier.ROUTINE,
            subject=None,
            title='密码对了，第二步验证错了',
            meaning='有人输对了密码却没过第二步；如果不是本人在登录，这个密码已经泄露。',
            first_step='看日志里是哪个账号；不是本人在登录，就马上重置它的密码。',
            reading=f'{chinese(EVENT_WINDOW)}内 {COUNT} 次',
            playbook=_METRICS_PLAYBOOK,
        ),
    ),
)

#: The canary's namespace, which holds its target, its route, its CronJob and
#: its rules, and which the grant names beside every gated namespace.
CANARY_NAMESPACE = 'auth-canary'

#: Where the canary's target is served on the portal's name, behind the gate.
#: No path of Authelia's own starts with it.
CANARY_PATH = '/canary'

#: Who passes the gate in front of the canary's target: nobody the canary
#: is, since it presents no credential.
_CANARY_ADMISSION = Admission(Group('admins'), Factor.ONE)

#: The canary's run. A run the controller cannot start by its starting
#: deadline is skipped rather than run late, so the next run is its retry.
AUTH_CANARY = ScheduledJob(
    alert='AuthCanary',
    does='登录保护巡检',
    means='每 5 分钟一次的登录保护检查没通过或没在跑，登录保护失效时可能没人发现。',
    namespace=CANARY_NAMESPACE,
    cronjob='auth-canary',
    period=dt.timedelta(minutes=5),
    deadline=dt.timedelta(minutes=1),
    starting_deadline=dt.timedelta(seconds=30),
    playbook=Citation('docs/operations.md', '10.2'),
)
_CANARY_SCHEDULE = '*/5 * * * *'

#: The canary's labels, its run's file in its ConfigMap, and the user and
#: group the curl image's `curl_user` is, by number.
_CANARY_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': AUTH_CANARY.cronjob}
_CANARY_SCRIPT = 'auth-canary.sh'
_CANARY_DIRECTORY = '/canary'
CANARY_USER = 100
#: The group the canary's image gives `CANARY_USER`, which is not its own number.
_CANARY_GROUP = 101

#: The canary's target: a stock static server, which answers whatever passes
#: the gate, on the unprivileged image's port.
_TARGET = f'{AUTH_CANARY.cronjob}-target'
_TARGET_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': _TARGET}
_TARGET_PORT = 8080

#: How long an alert of the open gate stays firing after the last reading that
#: holds a request let through. One open gate among the cloud nodes answers
#: only the runs that reach its node, and the window is what keeps the alert up
#: between them.
GATE_WINDOW = dt.timedelta(hours=1)

#: The window each reading of the counts is taken over, and how long after an
#: Envoy's first reading, or a gap in it, a request it takes is read
#: (`_let_through`).
_GATE_READING = dt.timedelta(minutes=5)


def _let_through(gateway: str) -> str:
    """The most requests the router took at `gateway` for the canary's target in any `_GATE_READING` of the last `GATE_WINDOW`; no value where it took none.

    The gate's filter stands ahead of the router
    (`operator/pkg/model/translation/envoy_http_connection_manager.go` L108-128
    at Cilium v1.20.4) and answers a refusal and a failed check itself, so none
    of the router's counts (`readings.ROUTER_TOOK`) grows for a request it did
    not let through. The counts by code do: the filter charges each refusal to
    the route's cluster under its code
    (`source/extensions/filters/http/ext_authz/ext_authz.cc` L1019-1031 at
    Envoy v1.39.5), so a canary's run that passes grows
    `envoy_cluster_upstream_rq` there, and no alert on the gate reads it.

    Each Envoy's count is held to its being read at the reading's start, so a
    count read again after a gap in its scrape, as across a loss of the home
    uplink, reads as nothing rather than as requests let through. What that
    gives up is a request in the count of an Envoy's first reading and one
    inside a gap longer than the reading. A request in the reading after
    either one is read once that reading has passed. A request that waited and was then sent is in two
    of the counts, so the value is the first of them that grew rather than
    their sum, and may be short of the requests taken.
    """
    cluster = readings.route_cluster(gateway, CANARY_NAMESPACE, _TARGET, _TARGET_PORT)
    over = conventions.duration(_GATE_READING)
    counts = (readings.series(metric, cluster, job=CILIUM_ENVOY_JOB) for metric in readings.ROUTER_TOOK)
    grew = ' or '.join(f'sum(increase({count}[{over}]) and {count} offset {over}) > 0' for count in counts)
    return f'max_over_time(({grew})[{conventions.duration(GATE_WINDOW)}:{conventions.duration(SCRAPE_INTERVAL)}])'


@dataclass(frozen=True)
class _OpenGate:
    """The alert that the gate is open at one Gateway the canary asks it at, and what that means to whoever reads it."""

    alert: str
    gateway: str
    title: str
    meaning: str


#: An alert for each Gateway the canary's route is on and each run asks: the
#: cluster's front, which the cloud nodes' Envoys answer, and the home's,
#: which the worker's does. That Envoy answers the home site's front on the
#: internet too, which is why the second speaks of both. Each has a name of
#: its own, since several alerts of one name are pushed as one, under one
#: title (operations.md §4).
_OPEN_GATES = (
    _OpenGate(
        'GateOpen',
        conventions.GATEWAY_INTERNET,
        '外网的登录保护可能失效',
        '有请求不该通过却通过了外网入口的登录检查，所有需要登录的应用现在可能从外网谁都能打开。',
    ),
    _OpenGate(
        'GateOpenAtHome',
        conventions.GATEWAY_LAN,
        '家里的登录保护可能失效',
        '有请求不该通过却通过了家里入口的登录检查，要登录的应用在家里网络上可能谁都能打开，直连家里的那些从外网也可能打开。',
    ),
)

#: The open gate's alerts (the module's docstring, under the canary), each
#: `urgent` (cluster/architecture.md §4.3). They are a group apart from the
#: scheduled-job family's rules over `AUTH_CANARY`, since they read the
#: gateway rather than the CronJob.
GATE_RULES = RuleGroup(
    'gate',
    tuple(
        AlertRule(
            alert=opened.alert,
            expr=_let_through(opened.gateway),
            tier=Tier.URGENT,
            subject=None,
            title=opened.title,
            meaning=opened.meaning,
            first_step='如果刚才不是你自己在测试，马上停掉这些应用。',
            reading=f'放行 {COUNT} 个请求（近 {chinese(GATE_WINDOW)}最多的 {chinese(_GATE_READING)}）',
            playbook=AUTH_CANARY.playbook,
        )
        for opened in _OPEN_GATES
    ),
)

# -- the configuration -----------------------------------------------------------


@dataclass(frozen=True)
class _Strategy:
    """How an authorization endpoint reads the subject: Authelia's strategy name, the schemes it is held to, and its cache."""

    name: str
    schemes: tuple[str, ...] = ()
    basic_cache: dt.timedelta | None = None
    """How long a Basic credential the strategy verified passes again without a verification; never where `None`.
    Authelia refuses it on a strategy not held to the Basic scheme
    (`internal/configuration/validator/server.go` L405-407 at v4.39.28)."""

    @property
    def basic_cache_lifespan(self) -> str | None:
        """`basic_cache` as the configuration's `scheme_basic_cache_lifespan` spells it."""
        return None if self.basic_cache is None else conventions.duration(self.basic_cache)


@dataclass(frozen=True)
class _Endpoint:
    """An authorization endpoint, served at `/api/authz/<name>`, and the strategies it reads the subject by."""

    name: str
    implementation: str
    strategies: tuple[_Strategy, ...]


#: The strategy each form of the gate asks the portal by: the session cookie,
#: or the `Authorization` header with the Basic scheme alone, which trusts a
#: credential it verified for `BASIC_CACHE`.
_GATE_STRATEGIES: Mapping[Gate, _Strategy] = {
    Gate.SESSION: _Strategy('CookieSession'),
    Gate.BASIC: _Strategy('HeaderAuthorization', ('Basic',), basic_cache=BASIC_CACHE),
}

#: The prefix Authelia serves its authorization endpoints under, each at its
#: name.
_AUTHZ_PREFIX = '/api/authz/'


def gate_endpoints(portal: Portal) -> tuple[_Endpoint, ...]:
    """The `ExtAuthz` endpoint of each form of the gate, at the path `portal` names for it.

    Envoy asks the endpoint at the form's path with the request's own path
    after it, so the path ends in `/`: Authelia reads what follows the
    endpoint's name as the path of the request it authorizes, and with no
    `/` between them it reads no path at all. A path outside the prefix, or
    one without the trailing `/`, is refused.
    """
    found: list[_Endpoint] = []
    for gate, path in portal.paths.items():
        if not (path.startswith(_AUTHZ_PREFIX) and path.endswith('/')):
            raise ValueError(f'the portal serves no authorization endpoint at {path}')
        name = path.removeprefix(_AUTHZ_PREFIX).rstrip('/')
        found.append(_Endpoint(name, 'ExtAuthz', (_GATE_STRATEGIES[gate],)))
    return tuple(found)


@dataclass(frozen=True)
class _Rule:
    domains: tuple[str, ...]
    resources: tuple[str, ...]
    subject: str
    policy: str


@dataclass(frozen=True)
class _Grant:
    policy: str
    subject: str


@dataclass(frozen=True)
class _Client:
    name: str
    id: str
    """As the YAML value the template writes, like the secret: an expression
    that reads a file, or the identifier itself."""
    secret: str
    grants: tuple[_Grant, ...]
    id_token: tuple[str, ...]
    pkce: bool
    token_endpoint_auth: str
    scopes: tuple[str, ...]
    grant_types: tuple[str, ...]
    redirect_uris: tuple[str, ...]


@dataclass(frozen=True)
class _Connector:
    name: str
    secret: str
    grants: tuple[_Grant, ...]
    audience: str
    token_endpoint_auth: str
    redirect_uris: tuple[str, ...]
    """Each as the YAML value the template writes, since one may be an
    expression that reads a file."""


#: Where the template puts a value under a key of an item of `clients` or of
#: `jwks`: the indentation a value of several lines is given as a block.
_ITEM_VALUE_INDENT = 10


def _secret(key: str, directory: str = _CONFIG_SECRETS_DIRECTORY) -> str:
    """The template expression Authelia replaces with the file `key` of the Secret mounted at `directory`, as a value of an item.

    `mindent` makes a value of several lines a block scalar at
    `_ITEM_VALUE_INDENT`, and `msquote` quotes a value of one line.
    """
    return f'{{{{ secret "{directory}/{key}" | mindent {_ITEM_VALUE_INDENT} "|" | msquote }}}}'


def _grants(policy: Iterable[conventions.sso.Grant]) -> tuple[_Grant, ...]:
    return tuple(_Grant(grant.factor.value, _subject(Group(grant.group))) for grant in policy)


def _client(client: conventions.sso.Client) -> _Client:
    refresh = conventions.sso.Scope.OFFLINE_ACCESS in client.scopes
    return _Client(
        name=client.name,
        id=json.dumps(client.name) if client.drawn else _secret(_client_key(client, 'ID')),
        secret=(
            _secret(client.name, _CLIENT_DIGESTS_DIRECTORY) if client.drawn else _secret(_client_key(client, 'SECRET'))
        ),
        grants=_grants(client.policy),
        id_token=tuple(claim.value for claim in client.id_token),
        pkce=client.pkce,
        token_endpoint_auth=client.token_endpoint_auth.value,
        scopes=tuple(scope.value for scope in client.scopes),
        # The scope that asks for a refresh token is granted only to a client
        # that may use the refresh grant.
        grant_types=('refresh_token', 'authorization_code') if refresh else ('authorization_code',),
        redirect_uris=conventions.sso.redirect_uris(client),
    )


def _connector(connector: conventions.sso.Connector) -> _Connector:
    if connector.redirects is conventions.sso.Redirects.SEALED:
        redirects = (_secret(conventions.sealed.connector_redirect_key(connector), _CONNECTOR_SECRETS_DIRECTORY),)
    else:
        redirects = tuple(json.dumps(address) for address in connector.redirects)
    return _Connector(
        name=connector.name,
        secret=_secret(conventions.sealed.connector_digest_key(connector), _CONNECTOR_SECRETS_DIRECTORY),
        grants=_grants(connector.policy),
        audience=conventions.sso.audience(conventions.routes.EXPOSURES[connector.resource]),
        token_endpoint_auth=connector.token_endpoint_auth.value,
        redirect_uris=redirects,
    )


def _rule(rule: AccessRule) -> _Rule:
    return _Rule(
        domains=rule.domains,
        resources=rule.resources,
        subject=_subject(rule.admission.subject),
        policy=rule.admission.factor.value,
    )


def _portal_host(exposure: Exposure) -> str:
    return conventions.sso.issuer(exposure).host


def portal_url(exposure: Exposure) -> str:
    """Where the portal is, as a browser is sent to it: the issuer its clients validate, what its configuration names it and the canary's redirect is held to."""
    return conventions.sso.issuer(exposure).url


def _canary_host(exposure: Exposure) -> str:
    """The name the canary asks at, the portal's, which resolves to the proxy's edge for a pod; refused where the portal is published past the proxy."""
    host = _portal_host(exposure)
    if not isinstance(conventions.sso.portal_row(exposure).internet, Proxied):
        raise ValueError(
            f'the portal at {host!r} is published past the proxy, so a request for its name from home is answered at '
            "home: the canary would read the gate at the worker's Envoy, which no visitor to the cluster's front reaches"
        )
    return host


def _canary_rule(exposure: Exposure) -> AccessRule:
    return AccessRule((_portal_host(exposure),), _CANARY_ADMISSION, resources=(f'^{CANARY_PATH}([/?].*)?$',))


def portal_configuration(exposure: Exposure, *, redis_host: str, redis_port: str) -> str:
    """Authelia's configuration, rendered for the portal at `exposure`'s row and its sessions' Redis, ahead of Authelia's own `template` filter."""
    portal = portal_url(exposure)
    canary = _canary_rule(exposure)
    clients = tuple(_client(client) for client in conventions.sso.CLIENTS)
    return templates.render(
        'kluster.components.apps.authelia',
        'templates/configuration.yml.j2',
        address=f'tcp://:{PORTAL.port}/',
        request_wait=conventions.duration(_REQUEST_WAIT),
        endpoints=gate_endpoints(PORTAL),
        zone=conventions.ZONE_PRIMARY,
        users=_USERS,
        redis_host=redis_host,
        redis_port=redis_port,
        portal=portal,
        # Where a browser that signed in with nowhere to go lands.
        landing=f'{portal}/settings',
        database=_DATABASE,
        smtp=f'smtp://{SMTP_HOST}:{SMTP_PORT}',
        identifier=_portal_host(exposure),
        sender=f'auth@{conventions.ZONE_PRIMARY}',
        max_retries=MAX_RETRIES,
        find_time=conventions.duration(FIND_TIME),
        ban_time=conventions.duration(_BAN_TIME),
        metrics=f'tcp://:{METRICS.port}{METRICS.path}',
        rules=tuple(_rule(rule) for rule in (*access_rules(), canary)),
        jwks_key=_secret(_JWKS_KEY),
        clients=clients,
        claims=tuple(client for client in clients if client.id_token),
        connectors=tuple(_connector(connector) for connector in conventions.sso.CONNECTORS),
        connector_access_token=conventions.duration(CONNECTOR_ACCESS_TOKEN),
        connector_refresh_token=conventions.duration(CONNECTOR_REFRESH_TOKEN),
    )


#: Where the peaks of the portal's containers were read, and the window that
#: holds every one of them but the server's.
_READ_IN = "this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`"
_READ_OVER = '2026-12-03 21:42Z to 2026-12-05 00:59Z'


# -- the server ------------------------------------------------------------------


async def _configuration(exposure: Exposure, redis: Store) -> str:
    """The server's configuration, its Redis the `Store` its pod waits for."""
    host, port = await resolve(redis.host, redis.port)
    return portal_configuration(exposure, redis_host=host, redis_port=port)


def _secret_files(secret: pulumi.Input[str]) -> k8s.core.v1.SecretVolumeSourceArgs:
    # Each file is the pod's group's to read alone.
    return k8s.core.v1.SecretVolumeSourceArgs(secret_name=secret, default_mode=0o440)


def _server(
    constraints: Constraints,
    image: ImagePin,
    config: k8s.core.v1.ConfigMap,
    secrets: pulumi.Input[str],
    config_secrets: pulumi.Input[str],
    connector_secrets: pulumi.Input[str],
    client_digests: pulumi.Input[str],
    storage: storage.Claim,
    redis: Store,
) -> k8s.core.v1.PodTemplateSpecArgs:
    """The server's pod, started after its sessions' Redis: Authelia, reading its configuration, its Secrets and its claim."""
    files = {key: f'{_SECRETS_DIRECTORY}/{key}' for key in SECRETS.keys}
    (storage_key,) = conventions.sealed.AUTHELIA_STORAGE_KEY.keys
    files[storage_key] = f'{_STORAGE_KEY_DIRECTORY}/{storage_key}'
    probe = k8s.core.v1.HTTPGetActionArgs(path='/api/health', port='http')
    container = k8s.core.v1.ContainerArgs(
        name=NAME,
        image=str(image),
        command=['authelia'],
        args=['--config', CONFIGURATION],
        ports=[
            k8s.core.v1.ContainerPortArgs(name='http', container_port=PORTAL.port, protocol='TCP'),
            METRICS.container_port(),
        ],
        env=[
            # The configuration is a template Authelia renders as it reads it.
            k8s.core.v1.EnvVarArgs(name='X_AUTHELIA_CONFIG_FILTERS', value='template'),
            # The Go runtime's soft limit on its own memory, which it collects
            # harder to stay under; without one it lets the freed hash buffers
            # lie as garbage until the heap doubles, past the container's
            # threshold and its limit.
            # Four verifications in flight at 128 MiB each over the idle 90 MiB
            # make 602 MiB of live heap.
            k8s.core.v1.EnvVarArgs(name='GOMEMLIMIT', value='640MiB'),
            *(k8s.core.v1.EnvVarArgs(name=f'AUTHELIA_{key}_FILE', value=path) for key, path in sorted(files.items())),
        ],
        startup_probe=k8s.core.v1.ProbeArgs(http_get=probe, period_seconds=5, failure_threshold=12),
        readiness_probe=k8s.core.v1.ProbeArgs(http_get=probe, period_seconds=5),
        liveness_probe=k8s.core.v1.ProbeArgs(http_get=probe, period_seconds=30, failure_threshold=5),
        # Every password verification is an argon2id at the stored hash's
        # parameters: 128 MiB over 8 lanes (m=131072,t=1,p=8), or 64 MiB three
        # times over 4 (m=65536,t=3,p=4). A basic gate verifies what its cache
        # cannot answer (`BASIC_CACHE`), and requests that come at once with
        # one name and password by one verification. So those in flight
        # together are different ones: wrong passwords, each another, and
        # sign-ins at the portal, each of which is verified by itself.
        # The CPU limit is 2 cores, under which a verification finishes before
        # the next piles on; a tighter one stretches each, and those in flight
        # at once grow until their buffers pass the memory limit. The reason
        # the memory limit is no lower: `GOMEMLIMIT` plus one more
        # verification's 128 MiB, 768 MiB, stay under its threshold, 772.8
        # MiB, from which the kernel all but stops the server
        # (`Memory.threshold`), since the runtime can overshoot its soft limit
        # while a burst's buffers are all live.
        # The CPU request is above what the server runs at, for a verification
        # on a worker that is full: one that comes alone costs up to 0.23 s of a
        # CPU, and the request leaves the server 0.31 CPU there
        # (cluster/nodes.md §4.2), so a sign-in or a Basic check still answers
        # within the second its users are owed (workloads.md §1).
        resources=Resources(
            Memory(request=96, limit=848),
            Cpu(request=60, limit=2000),
            Measured(
                working_set=221.7,
                memory_limit=848,
                cpu=0.0025,
                cpu_limit=2000,
                throttled=0.02,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window='2026-12-24 14:10Z to 2026-12-25 14:10Z',
                source=_READ_IN,
                start=Start.bounded(
                    binary=54.4,
                    heap=31.9,
                    cpu_limit=2000,
                    seconds=5,
                    nodes=(NodeClass.WORKER,),
                    window=55,
                    source='the start on the worker at 2026-12-07 11:18Z',
                ),
                note=(
                    'its own memory had a median of 95.9 MiB, and its CPU rate a 99th percentile of 0.0024 cores, each '
                    'the highest of its pods. That memory peaked at 163.3 MiB, so the day holds no burst of '
                    'verifications, which its limits leave room for: under a 512Mi limit, before 2026-12-04 05:05Z, '
                    'the server was killed for memory at a working set of 483.6 MiB'
                ),
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='config', mount_path=CONFIGURATION, sub_path=_CONFIG_FILE, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='secrets', mount_path=_SECRETS_DIRECTORY, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='config-secrets', mount_path=_CONFIG_SECRETS_DIRECTORY, read_only=True),
            k8s.core.v1.VolumeMountArgs(
                name='connector-secrets', mount_path=_CONNECTOR_SECRETS_DIRECTORY, read_only=True
            ),
            k8s.core.v1.VolumeMountArgs(name='client-digests', mount_path=_CLIENT_DIGESTS_DIRECTORY, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='storage-key', mount_path=_STORAGE_KEY_DIRECTORY, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='storage', mount_path=DATA),
            k8s.core.v1.VolumeMountArgs(name='tmp', mount_path=_TMP),
        ],
    )
    return pod(
        constraints,
        # The relay admits a sender by this label.
        labels={**LABELS, **conventions.MAIL_SENDER_LABEL},
        # A Service's link variables would land beside the server's own, and
        # Authelia reads every `AUTHELIA_` variable as configuration.
        enable_service_links=False,
        init_containers=starts_after(redis),
        containers=[container],
        volumes={
            'config': config,
            'secrets': _secret_files(secrets),
            'config-secrets': _secret_files(config_secrets),
            'connector-secrets': _secret_files(connector_secrets),
            'client-digests': _secret_files(client_digests),
            'storage-key': _secret_files(conventions.sealed.AUTHELIA_STORAGE_KEY.name),
            'storage': storage,
            'tmp': k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit=_TMP_SIZE),
        },
    )


# -- the sessions ----------------------------------------------------------------


def _redis(image: ImagePin, secrets: pulumi.Input[str], constraints: Constraints) -> k8s.core.v1.PodSpecArgs:
    """Redis's pod: the sessions in memory alone, behind the password the server's Secret carries."""
    container = k8s.core.v1.ContainerArgs(
        name='redis',
        image=str(image),
        # Redis is handed the password the server reads: the Secret's value
        # with every newline at its end trimmed, which is what Authelia trims
        # from a file it reads a secret from, and what the shell's command
        # substitution drops from its output. The kubelet passes the script on
        # as it is, since it leaves a `$(...)` that names none of the
        # container's variables alone. `redis-server` is the script's `$0`, and
        # the args are its `$@`. The shell stands in for the image's
        # entrypoint, which would load every module the image ships, for data
        # types that sessions do not use.
        command=[
            'sh',
            '-c',
            'exec redis-server --requirepass "$(printf %s "$REDIS_PASSWORD")" "$@"',
            'redis-server',
        ],
        # No snapshot and no append-only file: the sessions are not kept across
        # a restart.
        args=['--save', '', '--appendonly', 'no'],
        ports=[k8s.core.v1.ContainerPortArgs(name='redis', container_port=_REDIS_PORT, protocol='TCP')],
        env=[
            k8s.core.v1.EnvVarArgs(
                name='REDIS_PASSWORD',
                value_from=k8s.core.v1.EnvVarSourceArgs(
                    secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=secrets, key=_REDIS_PASSWORD)
                ),
            )
        ],
        readiness_probe=k8s.core.v1.ProbeArgs(
            tcp_socket=k8s.core.v1.TCPSocketActionArgs(port='redis'), period_seconds=10
        ),
        resources=Resources(
            Memory(request=16, limit=64),
            Cpu(request=10, limit=100),
            Measured(
                working_set=5.1,
                memory_limit=64,
                cpu=0.0067,
                cpu_limit=100,
                throttled=0.001,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window=_READ_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=37.2,
                    heap=3.0,
                    cpu_limit=100,
                    seconds=0,
                    nodes=(NodeClass.WORKER,),
                    window=600,
                    source=(
                        'the start on the worker at 2026-12-07 01:45Z; its binary redis-server and the libraries it '
                        'links'
                    ),
                ),
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='data', mount_path='/data')],
    )
    return k8s.core.v1.PodSpecArgs(
        automount_service_account_token=False,
        enable_service_links=False,
        **constraints.pod_fields(),
        security_context=restricted_pod(REDIS_USER, fs_group=REDIS_USER),
        containers=[container],
        # Its working directory, which it writes nothing to it keeps.
        volumes=[k8s.core.v1.VolumeArgs(name='data', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs())],
    )


# -- the canary ------------------------------------------------------------------


def _target(image: ImagePin) -> k8s.core.v1.ContainerArgs:
    return k8s.core.v1.ContainerArgs(
        name='target',
        image=str(image),
        ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=_TARGET_PORT, protocol='TCP')],
        readiness_probe=k8s.core.v1.ProbeArgs(
            tcp_socket=k8s.core.v1.TCPSocketActionArgs(port='http'), period_seconds=30
        ),
        resources=Resources(
            Memory(request=16, limit=32),
            Cpu(request=5, limit=50),
            Measured(
                working_set=12.7,
                memory_limit=32,
                cpu=0.000012,
                cpu_limit=50,
                throttled=0,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window=_READ_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=12.8,
                    heap=10.3,
                    cpu_limit=50,
                    seconds=31,
                    nodes=(NodeClass.WORKER,),
                    window=600,
                    source=(
                        'the start on the worker at 2026-12-05 10:45Z; its binary nginx and the libraries it links'
                    ),
                ),
            ),
        ).requirements(),
        security_context=restricted_container(),
        # The server writes its pid file and its caches under `/tmp`.
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='tmp', mount_path='/tmp')],
    )


def _canary_job(
    image: ImagePin, *, run: pulumi.Input[str], host: str, home: str, portal: str, constraints: Constraints
) -> k8s.batch.v1.JobTemplateSpecArgs:
    """The canary's run in curl's `image`: the script the ConfigMap `run` holds, asking `host` for the canary's path, where the name resolves and at the address `home`, a redirect held to `portal`."""
    container = k8s.core.v1.ContainerArgs(
        name='canary',
        image=str(image),
        command=['sh', f'{_CANARY_DIRECTORY}/{_CANARY_SCRIPT}'],
        env=[
            k8s.core.v1.EnvVarArgs(name='CANARY_HOST', value=host),
            k8s.core.v1.EnvVarArgs(name='CANARY_HOME', value=home),
            k8s.core.v1.EnvVarArgs(name='CANARY_PATH', value=CANARY_PATH),
            k8s.core.v1.EnvVarArgs(name='CANARY_PORTAL', value=portal),
        ],
        resources=Resources(
            Memory(request=8, limit=32),
            Cpu(request=5, limit=100),
            Estimate(
                'a run that is answered lasts seconds, spanning fewer than two of the 30-second scrapes, which a '
                'rate of its CPU needs, and a scrape catches its memory at one moment of it at most'
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='run', mount_path=_CANARY_DIRECTORY, read_only=True)],
    )
    return k8s.batch.v1.JobTemplateSpecArgs(
        spec=k8s.batch.v1.JobSpecArgs(
            active_deadline_seconds=int(AUTH_CANARY.deadline.total_seconds()),
            # A run asks again itself where nothing answers it, and one that
            # failed is a verdict: the next run is its retry.
            backoff_limit=0,
            template=k8s.core.v1.PodTemplateSpecArgs(
                metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(_CANARY_LABELS)),
                spec=k8s.core.v1.PodSpecArgs(
                    restart_policy='Never',
                    automount_service_account_token=False,
                    enable_service_links=False,
                    **constraints.pod_fields(),
                    security_context=restricted_pod(CANARY_USER, group=_CANARY_GROUP, fs_group=_CANARY_GROUP),
                    containers=[container],
                    volumes=[
                        k8s.core.v1.VolumeArgs(
                            name='run',
                            config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=run),
                        )
                    ],
                ),
            ),
        )
    )


# -- the component ---------------------------------------------------------------


class Authelia(Component, pulumi_type='kluster:apps:Authelia'):
    """The portal's namespace, its Secrets, configuration and claim, its server, its sessions, what the gate names, the canary, and what its exposure derives.

    `exposure` is its row of the route census, which holds the portal's own
    route, on `internet` and on `lan` (`conventions.sso.portal_row`).
    `image`, `redis_image`, `canary_image` and `target_image` are the pins of
    the server, its Redis, the canary's curl and its target. `secrets`
    and `config_secrets` are the ciphertexts `kluster.lib.k8s.sealed_ciphertext`
    reads for the ported `SECRETS` and `CONFIG_SECRETS`, `connector_secrets` and
    `storage_key` the ones it reads for `conventions.sealed.CONNECTOR_SECRETS`
    and `conventions.sealed.AUTHELIA_STORAGE_KEY`, and `writer_key` the
    ciphertext of the namespace's sealed writer key, which the claim's backups
    carry. `gated` is each namespace whose routes the gate guards, which the
    grant names beside the canary's. `fronts` is what the program read for
    `expose`. The providers arrive in `opts`: the Kubernetes provider for the
    cluster's objects, the Cloudflare one for its record, and the random one.
    """

    namespace: ApplicationNamespace
    canary_namespace: ApplicationNamespace
    secrets: crds.bitnami.v1alpha1.SealedSecret
    config_secrets: crds.bitnami.v1alpha1.SealedSecret
    connector_secrets: crds.bitnami.v1alpha1.SealedSecret
    client_secrets: Mapping[str, pulumi.Output[str]]
    """The secret of each `drawn` client, by the client's name, which the
    program hands the application."""
    client_digests: k8s.core.v1.Secret
    storage_key: crds.bitnami.v1alpha1.SealedSecret
    config: k8s.core.v1.ConfigMap
    data: storage.Claim
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service
    redis: k8s.apps.v1.Deployment
    redis_service: k8s.core.v1.Service
    grant: crds.gateway.v1.ReferenceGrant
    checks: crds.cilium.v2.CiliumNetworkPolicy
    target: k8s.apps.v1.Deployment
    target_service: k8s.core.v1.Service
    canary_route: crds.gateway.v1.HTTPRoute
    canary_run: k8s.core.v1.ConfigMap
    canary: k8s.batch.v1.CronJob
    canary_rules: k8s.apiextensions.CustomResource

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        image: ImagePin,
        redis_image: ImagePin,
        canary_image: ImagePin,
        target_image: ImagePin,
        secrets: Ciphertext,
        config_secrets: Ciphertext,
        connector_secrets: Ciphertext,
        storage_key: Ciphertext,
        writer_key: Ciphertext,
        gated: Sequence[str],
        fronts: InternetPoolMembers,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        portal = portal_url(exposure)
        canary_host = _canary_host(exposure)
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAMESPACE, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace, uplink_down=True)
        self.canary_namespace = application_namespace(
            f'{name}-canary-namespace', name=CANARY_NAMESPACE, opts=self.child_opts()
        )
        # Read off each namespace, so each object in it waits for it.
        namespace = self.namespace.namespace.metadata.name
        canary_namespace = self.canary_namespace.namespace.metadata.name
        # A value or a claim names its namespace as a string, so its object
        # waits for it here.
        behind = self.child_opts(depends_on=[self.namespace.namespace])

        self.secrets = sealed_value(f'{name}-secrets', SECRETS, ciphertext=secrets, opts=behind)
        self.config_secrets = sealed_value(
            f'{name}-config-secrets', CONFIG_SECRETS, ciphertext=config_secrets, opts=behind
        )
        self.connector_secrets = sealed_value(
            f'{name}-connector-secrets',
            conventions.sealed.CONNECTOR_SECRETS,
            ciphertext=connector_secrets,
            opts=behind,
        )
        drawn = {
            client.name: random.RandomPassword(
                f'{name}-client-{client.name}',
                # Within the 72 bytes `bcrypt` reads of a password, and in
                # characters that a header and a form carry as they are.
                length=64,
                special=False,
                opts=self.child_opts(),
            )
            for client in conventions.sso.CLIENTS
            if client.drawn
        }
        self.client_secrets = {client: secret.result for client, secret in drawn.items()}
        # The digest that the state keeps beside the password, so it is one
        # value for as long as the password is.
        self.client_digests = k8s.core.v1.Secret(
            f'{name}-client-digests',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=namespace),
            immutable=True,
            string_data={client: secret.bcrypt_hash for client, secret in drawn.items()},
            opts=self.child_opts(),
        )
        self.storage_key = sealed_value(
            f'{name}-storage-key', conventions.sealed.AUTHELIA_STORAGE_KEY, ciphertext=storage_key, opts=behind
        )
        self.redis = k8s.apps.v1.Deployment(
            f'{name}-redis',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=_REDIS, namespace=namespace, annotations={'reloader.stakater.com/auto': 'true'}
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(_REDIS_LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(_REDIS_LABELS)),
                    spec=_redis(redis_image, self.secrets.metadata.name, self.constraints),
                ),
            ),
            opts=self.child_opts(),
        )
        self.redis_service = k8s.core.v1.Service(
            f'{name}-redis',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=_REDIS, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(_REDIS_LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='redis', port=_REDIS_PORT, target_port='redis')],
            ),
            opts=self.child_opts(),
        )
        sessions = Store(service=self.redis_service, workload=self.redis)

        # The server reads its configuration at its start.
        self.config = immutable_config_map(
            name,
            namespace=namespace,
            data={_CONFIG_FILE: async_output(lambda: _configuration(exposure, sessions))},
            opts=self.child_opts(),
        )
        self.data = storage.claim(
            f'{name}-storage',
            _CLAIM,
            _CLAIM_GIB,
            storage.backed(conventions.PRECIOUS, writer_key),
            namespace=NAMESPACE,
            uid=AUTHELIA_USER,
            generation=1,
            protect=True,
            opts=behind,
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pod when the sealing controller updates a
                # Secret it reads; the server reads them only at its start.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # One server owns the database: a second pod beside the old
                # one would open it too.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=_server(
                    self.constraints,
                    image,
                    self.config,
                    self.secrets.metadata.name,
                    self.config_secrets.metadata.name,
                    self.connector_secrets.metadata.name,
                    self.client_digests.metadata.name,
                    self.data,
                    sessions,
                ),
            ),
            opts=self.child_opts(depends_on=[self.storage_key]),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=PORTAL.service, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=PORTAL.port, target_port='http', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )
        self.grant = crds.gateway.v1.ReferenceGrant(
            f'{name}-gate',
            metadata=k8s.meta.v1.ObjectMetaArgs(name='gate', namespace=namespace),
            spec=crds.gateway.v1.ReferenceGrantSpecArgs(
                from_=[
                    crds.gateway.v1.ReferenceGrantSpecFromArgs(
                        group='gateway.networking.k8s.io', kind='HTTPRoute', namespace=gated_namespace
                    )
                    for gated_namespace in sorted({*gated, CANARY_NAMESPACE})
                ],
                to=[crds.gateway.v1.ReferenceGrantSpecToArgs(group='', kind='Service', name=PORTAL.service)],
            ),
            opts=self.child_opts(),
        )
        self.checks = check_allow(f'{name}-checks', PORTAL, selector=LABELS, opts=behind)
        scraped(f'{name}-metrics', METRICS, namespace=namespace, opts=self.child_opts())

        self.target = k8s.apps.v1.Deployment(
            f'{name}-canary-target',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=_TARGET, namespace=canary_namespace),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(_TARGET_LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(_TARGET_LABELS)),
                    spec=k8s.core.v1.PodSpecArgs(
                        automount_service_account_token=False,
                        enable_service_links=False,
                        **self.constraints.pod_fields(),
                        security_context=restricted_pod(),
                        containers=[_target(target_image)],
                        volumes=[k8s.core.v1.VolumeArgs(name='tmp', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs())],
                    ),
                ),
            ),
            opts=self.child_opts(),
        )
        self.target_service = k8s.core.v1.Service(
            f'{name}-canary-target',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=_TARGET, namespace=canary_namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(_TARGET_LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=_TARGET_PORT, target_port='http')],
            ),
            opts=self.child_opts(),
        )
        self.canary_route = crds.gateway.v1.HTTPRoute(
            f'{name}-canary',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=AUTH_CANARY.cronjob, namespace=canary_namespace),
            spec=crds.gateway.v1.HTTPRouteSpecArgs(
                parent_refs=[
                    crds.gateway.v1.HTTPRouteSpecParentRefsArgs(
                        name=opened.gateway, namespace=conventions.GATEWAY_NAMESPACE
                    )
                    for opened in _OPEN_GATES
                ],
                hostnames=[_portal_host(exposure)],
                rules=[
                    crds.gateway.v1.HTTPRouteSpecRulesArgs(
                        matches=[
                            crds.gateway.v1.HTTPRouteSpecRulesMatchesArgs(
                                path=crds.gateway.v1.HTTPRouteSpecRulesMatchesPathArgs(
                                    type='PathPrefix', value=CANARY_PATH
                                )
                            )
                        ],
                        filters=[gate_filter(Gate.SESSION)],
                        backend_refs=[
                            crds.gateway.v1.HTTPRouteSpecRulesBackendRefsArgs(
                                name=self.target_service.metadata.name, port=_TARGET_PORT
                            )
                        ],
                    )
                ],
            ),
            opts=self.child_opts(),
        )
        self.canary_run = immutable_config_map(
            f'{name}-canary',
            namespace=canary_namespace,
            data={_CANARY_SCRIPT: templates.load('kluster.components.apps.authelia', f'templates/{_CANARY_SCRIPT}')},
            opts=self.child_opts(),
        )
        starting = AUTH_CANARY.starting_deadline
        self.canary = k8s.batch.v1.CronJob(
            f'{name}-canary',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=AUTH_CANARY.cronjob, namespace=canary_namespace),
            spec=k8s.batch.v1.CronJobSpecArgs(
                schedule=_CANARY_SCHEDULE,
                concurrency_policy='Forbid',
                starting_deadline_seconds=int(starting.total_seconds()) if starting is not None else None,
                successful_jobs_history_limit=1,
                failed_jobs_history_limit=3,
                job_template=_canary_job(
                    canary_image,
                    run=self.canary_run.metadata.name,
                    host=canary_host,
                    home=str(conventions.LAN_POOL.default_vip.v4),
                    portal=portal,
                    constraints=self.constraints,
                ),
            ),
            # A run asks the route at each of its Gateways.
            opts=self.child_opts(depends_on=[self.canary_run, self.canary_route]),
        )
        self.canary_rules = operator_object(
            f'{name}-canary',
            kind='VMRule',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=AUTH_CANARY.cronjob, namespace=canary_namespace),
            spec={
                'groups': [
                    rule_group_spec(RuleGroup(AUTH_CANARY.cronjob, scheduled_job_rules(AUTH_CANARY))),
                    rule_group_spec(GATE_RULES),
                ]
            },
            opts=self.child_opts(),
        )

        expose(
            name,
            exposure,
            namespace=namespace,
            backend=Backend(service=self.service.metadata.name, port=PORTAL.port),
            selector=None,
            fronts=fronts,
            opts=self.child_opts(),
        )

        self.register_outputs({})
