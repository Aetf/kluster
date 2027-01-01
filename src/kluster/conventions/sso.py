"""The single sign-on census: every OpenID Connect client the portal registers.

Authelia is the installation's OpenID Connect provider, and each application
that signs in through it is one of its clients. A client is a contract between
two components: the portal's, which registers it, and the application's, which
asks for it. What both have to agree on is a row of `CLIENTS` -- where the
portal may send a browser back to, who may sign in and with how many factors,
how the application proves it is the client, what it asks for and where it
reads what it gets. Every program that configures a side of a client reads
the census, which is what places it here: `apps`, which renders Authelia's
client list and gives each application its client, and `k8s-base`, which hands
the monitoring component Grafana's, which signs Grafana in through it
(`kluster.components.monitoring.grafana`, declarative/workloads.md §4).

**The census carries every client the legacy authentication service carried,
from Wave A1.** At A1's cut the new service takes the portal's name, and every
legacy application signs in there from then on, so an application that has not
moved has its client already, under the host it keeps across its move. The
census tests hold every client's host to a name that a route row publishes or
that the `dns` stack points at the legacy VPS, in the zone the client names.
Where the gateway's proxy still serves the application under the retiring LAN
zone, its redirect paths are registered under that name too, which
`redirect_uris` derives from `conventions.gateway.LEGACY_VHOSTS`: the name
leaves the client's registration with the vhost's row, and nothing here is
edited for it.

**A client is paired with its application's exposure**, which the program
hands the application's component beside it (`client_of`). The exposure is
the one `conventions.routes.EXPOSURES` keys by the client's name, but for a
client whose application is keyed by another (`application`): Grafana's,
`grafana`, whose exposure is keyed by the monitoring namespace, where its
Service is (`GRAFANA_APPLICATION`). The census tests hold each pair: the
client's host is its application's route row on `internet`, with no gate, in
the client's zone alone, held by the legacy VPS or not. So a component
renders the address it answers at from its client (`Client.served`) and checks
its exposure against nothing.

**A client's identifier and secret are not here.** Every client is
confidential. Both halves of one the legacy service registered are sealed in
the configuration of the stack that declares its consumer: the legacy
ciphertext as it is where the consumer keeps its legacy namespace, sealed
afresh where it does not (declarative/workloads.md §5). One registered here
first, whose two sides `apps` declares, says so (`Client.drawn`): the program
draws its secret, and its identifier is its name.

**Who may sign in is a list of groups, each with its factors, and nothing
else.** A grant names a group and no network: the address the portal sees a
browser at is the browser's own word (declarative/cluster-infra.md §2), so a
rule keyed on it would be one the browser chooses to meet. A subject in none of
a client's groups, a subject with no groups included, is refused: the portal
renders every policy with `default_policy: deny`, because Authelia's own
default is `two_factor`, and no grant names everyone.

**A client reaches the issuer inside the cluster at its home address**
(`Issuer`, `issuer`). The issuer a client validates is the portal's public
name, so its server calls the portal by that name. The cluster's DNS passes a
public name on to the public resolvers, Talos' defaults on the worker, which a
pod at home reaches only through the uplink, as it does the proxy's edge their
answer names, since the portal's row is proxied. The portal's row therefore carries a home side on `lan`, which the
`dns` stack rewrites the name to at home (declarative/dns.md §3), and the
issuer carries the same address for the client's pod to dial the name at: a
host alias every client's serving pod carries, and so does a resource server's,
which reads the portal's published keys there
(`kluster.components.apps.issuer_aliases`). Every other call inside the
cluster goes to a Service by its name in the cluster.

**An agent surface at a vendor is a client too, and a census of its own**
(`CONNECTORS`): a connector a person adds at the vendor, which calls a resource
server here with a token the portal issues for it. None of what makes a
`Client` holds of one. Its redirect addresses are at the vendor's host, it is
no application of the installation, and every connector calls one resource
server, where a client has an application of its own. The portal registers each
of them beside the clients (`kluster.components.apps.authelia`).

Authelia's access-control rules for the applications behind the gate are its
own configuration and stay in its component: they are keyed by route, not by
client.

Read qualified -- `conventions.sso.CLIENTS`, `conventions.sso.Client` --
because the names are common nouns that mean this one thing only while the
portal stands beside them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum, StrEnum
from ipaddress import IPv4Address, IPv6Address, ip_address
from types import MappingProxyType
from typing import Literal, final
from urllib.parse import urlsplit

import kluster.conventions.gateway as gateway
from kluster.conventions.cluster import MONITORING_NAMESPACE
from kluster.conventions.dns import ALL_ZONES, ZONE_PRIMARY
from kluster.conventions.routes import Exposure, Held, Route
from kluster.conventions.site import LAN_POOL

__all__ = (
    'CLIENTS',
    'CONNECTORS',
    'GRAFANA_APPLICATION',
    'MCP_PATH',
    'MEMORY_APPLICATION',
    'PORTAL_APPLICATION',
    'Claim',
    'Client',
    'Connector',
    'Factor',
    'Grant',
    'Issuer',
    'Redirects',
    'Scope',
    'TokenEndpointAuth',
    'application',
    'audience',
    'client_of',
    'issuer',
    'portal_row',
    'redirect_uris',
    'resource_row',
    'vendor_redirect_fault',
)


@final
class Factor(StrEnum):
    """How many factors a grant asks of a subject, as Authelia's policies name them."""

    ONE = 'one_factor'
    TWO = 'two_factor'


@dataclass(frozen=True)
class Grant:
    """A group whose members may sign in to a client, with the factors it asks of them."""

    group: str
    factor: Factor

    def __post_init__(self) -> None:
        if not self.group:
            raise ValueError('a grant names no group, so it would admit every subject the portal knows')


def _hold_policy(policy: tuple[Grant, ...], what: str) -> None:
    """Refuses, naming `what` it is the policy of, one that grants nobody or one group twice."""
    if not policy:
        raise ValueError(f'{what} grants no group, so nobody can sign in')
    groups = [grant.group for grant in policy]
    if len(groups) != len(set(groups)):
        raise ValueError(f'{what} grants a group twice, and only the first grant ever applies: {groups}')


@final
class TokenEndpointAuth(StrEnum):
    """How the application proves at the token endpoint that it is the client, as Authelia's `token_endpoint_auth_method` names it."""

    #: The identifier and secret in the `Authorization` header.
    BASIC = 'client_secret_basic'
    #: The identifier and secret in the form body.
    POST = 'client_secret_post'


@final
class Scope(StrEnum):
    """A scope the application asks for, and the portal grants."""

    OPENID = 'openid'
    PROFILE = 'profile'
    EMAIL = 'email'
    GROUPS = 'groups'
    #: A refresh token, which the portal issues only to a client that may use
    #: the refresh grant: the scope implies the grant.
    OFFLINE_ACCESS = 'offline_access'


@final
class Claim(StrEnum):
    """A claim the portal puts in the ID token, which it does only where the scope that grants it was granted."""

    EMAIL = 'email'
    EMAIL_VERIFIED = 'email_verified'
    NAME = 'name'
    PREFERRED_USERNAME = 'preferred_username'

    @property
    def scope(self) -> Scope:
        """The scope that grants the claim (OpenID Connect Core 1.0 §5.4)."""
        match self:
            case Claim.EMAIL | Claim.EMAIL_VERIFIED:
                return Scope.EMAIL
            case Claim.NAME | Claim.PREFERRED_USERNAME:
                return Scope.PROFILE


#: The schemes a redirect address at a host takes; a native redirect takes a
#: scheme of the application's own instead.
_WEB_SCHEMES = ('http', 'https')


@dataclass(frozen=True)
class Client:
    """One application's client, named after what signs in through it, and paired with its application's exposure (`application`).

    The portal names the client's authorization policy, and its ID-token
    claims where it has any, after `name` too.
    """

    name: str
    host: str
    """The label the web redirect addresses are under, in `zone`: the name the
    application keeps across its move."""
    paths: tuple[str, ...]
    """The web redirect addresses' paths under `host`, each from its leading `/`."""
    policy: tuple[Grant, ...]
    """Who may sign in, matched in order: the first grant whose group holds
    the subject applies, and a subject no grant holds is refused."""
    token_endpoint_auth: TokenEndpointAuth
    scopes: tuple[Scope, ...]
    zone: str = ZONE_PRIMARY
    """One zone: an application that signs in through the portal is served in
    one zone, since a second public name for it is a sign-in the portal
    refuses (declarative/dns.md §2). A client is registered under a second
    name only while a row of `conventions.gateway.LEGACY_VHOSTS` carries its
    host's label, which `redirect_uris` derives."""
    pkce: bool = False
    """Whether the portal requires a PKCE challenge, by S256, which the
    application then sends."""
    id_token: tuple[Claim, ...] = ()
    """The claims the portal puts in the ID token beside the standard ones,
    for an application that reads its claims there and never asks the
    userinfo endpoint."""
    native: tuple[str, ...] = ()
    """Redirect addresses under a scheme of the application's own, which its
    native app answers on the device rather than any host."""
    drawn: bool = False
    """Whether the program draws the client's secret, where the portal's
    component is declared, and hands it to the application's: nothing of it is
    sealed, and a new one is drawn by replacing it in the state. The client's
    identifier is then its name in the clear, as a connector's is: whoever
    guesses it starts a sign-in, which the portal asks its factors for."""

    def __post_init__(self) -> None:
        what = f'the client {self.name!r}'
        if not self.name:
            raise ValueError('a client has no name, and its policy and claims are named after it')
        if not self.host:
            raise ValueError(f'{what} names no host for its redirect addresses')
        if not self.paths:
            raise ValueError(f'{what} has no redirect address under its host')
        if bad := [path for path in self.paths if not path.startswith('/')]:
            raise ValueError(f'{what} has a redirect path that does not start at the root: {bad}')
        _hold_policy(self.policy, what)
        if Scope.OPENID not in self.scopes:
            raise ValueError(f'{what} does not ask for `openid`, which is what makes a request OpenID Connect')
        if ungranted := [claim for claim in self.id_token if claim.scope not in self.scopes]:
            raise ValueError(f'{what} reads claims from the ID token under no scope it asks for: {ungranted}')
        if web := [uri for uri in self.native if urlsplit(uri).scheme in (*_WEB_SCHEMES, '')]:
            raise ValueError(f"{what} has a native redirect under a web scheme or none, which is a host's: {web}")

    @property
    def served(self) -> str:
        """Where the application answers, which its web redirect paths are under: its host in its zone, over HTTPS."""
        return f'https://{self.host}.{self.zone}'


def redirect_uris(client: Client) -> tuple[str, ...]:
    """Every redirect address the portal registers for `client`: its paths under each name it is served at, then its native ones.

    The names are its host in its zone, then the legacy LAN name of each row
    of `conventions.gateway.LEGACY_VHOSTS` under the same label.
    """
    served = [
        client.served,
        *(f'https://{vhost.host}' for vhost in gateway.LEGACY_VHOSTS if vhost.label == client.host),
    ]
    return (*(f'{url}{path}' for url in served for path in client.paths), *client.native)


@dataclass(frozen=True)
class Issuer:
    """The portal as a client's server reaches it: the issuer it validates, and the addresses its pod dials the issuer's name at."""

    url: str
    """The issuer's identifier, which the client discovers the portal's
    endpoints under."""
    addresses: tuple[IPv4Address | IPv6Address, ...] = ()
    """Where a pod in the cluster reaches the issuer's name, at most one
    address per family; none where the name resolves for a pod as it does
    anywhere else."""

    def __post_init__(self) -> None:
        if not self.host:
            raise ValueError(f'the issuer {self.url!r} names no host')
        if self.addresses and _is_address(self.host):
            raise ValueError(f'the issuer {self.url!r} is an address, so there is no name for a pod to dial elsewhere')
        families = [address.version for address in self.addresses]
        if len(families) != len(set(families)):
            raise ValueError(
                f'the issuer {self.url!r} is at two addresses of one family, and a pod dials one of them: '
                f'{[str(address) for address in self.addresses]}'
            )

    @property
    def host(self) -> str:
        """The name the issuer is at, which a client's pod resolves."""
        return urlsplit(self.url).hostname or ''


def _is_address(host: str) -> bool:
    try:
        _ = ip_address(host)
    except ValueError:
        return False
    return True


#: The portal's application: the key of its exposure in
#: `conventions.routes.EXPOSURES`, which `portal_row` and `issuer` read.
PORTAL_APPLICATION = 'authelia'

#: Grafana's application: the key of its exposure in
#: `conventions.routes.EXPOSURES`, which is the monitoring namespace, where
#: Grafana's Service is, since the front door's readings read a held-open
#: route's key as the namespace of its Service
#: (`conventions.routes.Route.answers`).
GRAFANA_APPLICATION = MONITORING_NAMESPACE

#: Each client whose application's exposure is keyed by another name than the
#: client's, by the client's name.
_APPLICATIONS: Mapping[str, str] = MappingProxyType({'grafana': GRAFANA_APPLICATION})


def application(client: Client) -> str:
    """The key of `client`'s application in `conventions.routes.EXPOSURES`: the client's name, or the key `_APPLICATIONS` gives it."""
    return _APPLICATIONS.get(client.name, client.name)


def client_of(key: str) -> Client:
    """The client of the application keyed `key` in `conventions.routes.EXPOSURES` (`application`); refused, naming the key, where the census holds none, or more than one."""
    found = [client for client in CLIENTS if application(client) == key]
    if len(found) != 1:
        raise ValueError(
            f"{len(found)} clients of the census are the application {key!r}'s, where its component takes one"
        )
    return found[0]


def portal_row(exposure: Exposure) -> Route:
    """The portal's own row of its exposure: the one route on `internet`, in the primary zone, ungated, with a home side on `lan`.

    The primary zone is where the portal sets its session cookie. A gate on
    the row would send a browser to the portal to reach the portal. The home
    side is what answers the name at home, for a browser through the `dns`
    stack's rewrite and for a client's pod through `issuer`, which a client
    of a portal on `internet` alone reaches only through the uplink.
    """
    rows = [held.row if isinstance(held, Held) else held for held in exposure.routes]
    served = [row for row in rows if isinstance(row, Route) and row.internet is not None]
    if len(served) != 1 or ZONE_PRIMARY not in served[0].zones:
        raise ValueError(
            'the portal is reached at one route on `internet`, in the primary zone, where its session cookie is set'
        )
    (row,) = served
    if row.gate is not None:
        raise ValueError(f'the portal at {row.host!r} is gated by itself, so nobody could reach it to sign in')
    if row.lan is None:
        raise ValueError(
            f'the portal at {row.host!r} has no home side on `lan`, so neither a browser at home nor a client in the '
            'cluster reaches it while the uplink is down'
        )
    return row


def issuer(exposure: Exposure) -> Issuer:
    """The issuer of the portal at `exposure`: its row's name in the primary zone, over HTTPS, at the `lan` VIP.

    The addresses are the `lan` VIP in both families, the answer the `dns`
    stack's rewrite gives the name at home. While the legacy VPS holds the
    row (`Held`) there are none, as there is no rewrite: the name resolves
    where the legacy side publishes it, for a pod as for a browser, until
    the cut.
    """
    row = portal_row(exposure)
    held = any(isinstance(it, Held) and it.row == row for it in exposure.routes)
    vip = LAN_POOL.default_vip
    return Issuer(f'https://{row.host}.{ZONE_PRIMARY}', () if held else (vip.v4, vip.v6))


#: The two groups that a client admits beside a group of its own, where it is
#: for whoever they hold.
_ADMINS = 'admins'
_USERS = 'users'

#: Every application the portal signs people in to.
CLIENTS: tuple[Client, ...] = (
    Client(
        'immich',
        'photos',
        ('/auth/login', '/user-settings', '/api/oauth/mobile-redirect'),
        policy=(
            Grant(_ADMINS, Factor.TWO),
            Grant(_USERS, Factor.TWO),
            Grant('immich-users', Factor.TWO),
        ),
        token_endpoint_auth=TokenEndpointAuth.POST,
        scopes=(Scope.OPENID, Scope.EMAIL, Scope.PROFILE),
        native=('app.immich:///oauth-callback',),
    ),
    Client(
        'jellyfin',
        'tube',
        ('/sso/OID/redirect/Authelia',),
        policy=(
            Grant(_ADMINS, Factor.TWO),
            Grant(_USERS, Factor.ONE),
            Grant('jellyfin-users', Factor.ONE),
        ),
        token_endpoint_auth=TokenEndpointAuth.POST,
        scopes=(Scope.OPENID, Scope.PROFILE, Scope.GROUPS),
        pkce=True,
    ),
    Client(
        'grafana',
        'mon',
        ('/login/generic_oauth',),
        policy=(
            Grant(_ADMINS, Factor.TWO),
            Grant(_USERS, Factor.TWO),
            Grant('grafana-users', Factor.TWO),
        ),
        token_endpoint_auth=TokenEndpointAuth.BASIC,
        scopes=(Scope.OPENID, Scope.PROFILE, Scope.GROUPS, Scope.EMAIL, Scope.OFFLINE_ACCESS),
        pkce=True,
    ),
    # SplitPro's NextAuth provider sends no PKCE challenge and builds its
    # profile from the ID token alone; the email is the only key it matches
    # people by, and the name seeds a new user's display name. Expenses are
    # shared with people who have no business in `users`, so it admits a
    # group of its own, at one factor.
    Client(
        'splitpro',
        'split',
        # NextAuth derives the path from the provider's lowercased name.
        ('/api/auth/callback/authelia',),
        policy=(
            Grant(_ADMINS, Factor.ONE),
            Grant(_USERS, Factor.ONE),
            Grant('splitpro-users', Factor.ONE),
        ),
        token_endpoint_auth=TokenEndpointAuth.BASIC,
        scopes=(Scope.OPENID, Scope.PROFILE, Scope.EMAIL),
        id_token=(Claim.EMAIL, Claim.EMAIL_VERIFIED, Claim.NAME),
    ),
    # The homeserver provisions an account for whoever the portal lets
    # through, so this policy is the only gate on who gets one; one factor,
    # because a Matrix client takes this flow on every new device. It reads
    # its claims from the ID token alone: the localpart, the display name and
    # the email.
    Client(
        'matrix',
        'matrix',
        ('/_continuwuity/oidc/complete',),
        policy=(
            Grant(_ADMINS, Factor.ONE),
            Grant(_USERS, Factor.ONE),
            Grant('matrix-users', Factor.ONE),
        ),
        token_endpoint_auth=TokenEndpointAuth.BASIC,
        scopes=(Scope.OPENID, Scope.PROFILE, Scope.EMAIL),
        id_token=(Claim.PREFERRED_USERNAME, Claim.NAME, Claim.EMAIL),
    ),
    # The torrents' page, `qui`. Whoever signs in there can have the torrent
    # server run a program, over the whole of the NAS's export, so it admits a
    # group of its own, and neither `admins` nor `users`, which the others
    # share.
    Client(
        'qbittorrent',
        'bt',
        ('/api/auth/oidc/callback',),
        policy=(Grant('bt-users', Factor.TWO),),
        token_endpoint_auth=TokenEndpointAuth.BASIC,
        scopes=(Scope.OPENID, Scope.PROFILE, Scope.EMAIL),
        pkce=True,
        drawn=True,
    ),
)


# -- the connectors: the agent surfaces at a vendor ----------------------------


#: What a connector's name is spelled in: one word an address, a Secret's data
#: key and a line of front matter each carry as it is.
_CONNECTOR_NAME = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*')

#: The characters an address is written in (RFC 3986 §2). `urlsplit` drops a
#: tab and a line break without a word, so an address is held to them first.
_ADDRESS = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")


def vendor_redirect_fault(address: str) -> str:
    """Why `address` is no redirect address of a connector; empty where it is one.

    One is a whole `https` address at a host outside every zone of the
    installation, with no fragment (RFC 6749 §3.1.2) and no user in it. An
    address in one of those zones is an application's, which is a `Client`.
    The answer never quotes the address, since a sealed one is asked about too
    (`Redirects.SEALED`).
    """
    if _ADDRESS.fullmatch(address) is None:
        return 'it is empty, or holds a character no address is written in'
    try:
        parts = urlsplit(address)
        _ = parts.port
    except ValueError:
        return 'it does not read as an address'
    host = (parts.hostname or '').rstrip('.')
    if parts.scheme != 'https' or not host:
        return 'it is not a whole `https` address, or is one still percent-encoded'
    if parts.username is not None or '#' in address:
        return 'it carries a user or a fragment, which no redirect address does'
    if any(host == zone or host.endswith(f'.{zone}') for zone in ALL_ZONES):
        return "its host is in a zone of the installation, where a redirect address is an application's"
    return ''


@final
class Redirects(Enum):
    """Where a connector's redirect address is, when it is not in the census."""

    SEALED = 'sealed'
    """In the connectors' sealed value, beside the connector's digest
    (`conventions.sealed.CONNECTOR_SECRETS`): the vendor makes the address of
    an identifier of the operator's own connector, and this repository is
    public. There is one, and a connector added again has another."""


@dataclass(frozen=True)
class Connector:
    """One agent surface at a vendor, which a person signs in through the portal and which then calls a resource server here.

    `name` is the client identifier too, in the clear, unlike a `Client`'s: the
    resource server reads it from the token to say which surface called. A
    guessed identifier starts a sign-in, which the portal asks its factors for.

    What every connector shares is no field: each is confidential, and holds
    PKCE by S256, the scopes `openid` and `offline_access`, the refresh grant,
    and access tokens signed with RS256 for the one audience of its resource
    server (`audience`).
    """

    name: str
    resource: str
    """The resource server it calls, by its key in `conventions.routes.EXPOSURES`."""
    redirects: tuple[str, ...] | Literal[Redirects.SEALED]
    """Where the portal may send a browser back to, each address whole, or the
    marker that the one address is sealed."""
    policy: tuple[Grant, ...]
    """Who may sign in, matched as a `Client`'s is."""
    token_endpoint_auth: TokenEndpointAuth

    def __post_init__(self) -> None:
        what = f'the connector {self.name!r}'
        if _CONNECTOR_NAME.fullmatch(self.name) is None:
            raise ValueError(f'{what} is not named in lower-case words joined by `-`, which its identifier is')
        # What Authelia 4.39.28 refuses of a registration, and the pattern does not.
        if len(self.name) > 100:
            raise ValueError(f'{what} is longer than the 100 characters the portal takes as a client identifier')
        if self.name == 'deny':
            raise ValueError(f"{what} is named as the portal's refusing policy, and its own policy is named after it")
        if not self.resource:
            raise ValueError(f'{what} names no resource server, so its tokens would be for nobody')
        if self.redirects is not Redirects.SEALED:
            if not self.redirects:
                raise ValueError(f'{what} has no redirect address, in the census or sealed')
            if len(self.redirects) != len(set(self.redirects)):
                raise ValueError(f'{what} has a redirect address twice, which the portal refuses')
            for address in self.redirects:
                if fault := vendor_redirect_fault(address):
                    raise ValueError(f'{what} has the redirect address {address!r}: {fault}')
        _hold_policy(self.policy, what)


#: Where a resource server answers under its name: the MCP endpoint, which is
#: the address a person gives a connector.
MCP_PATH = '/mcp'


def resource_row(exposure: Exposure) -> Route:
    """The row a resource server is called at: the one route of its exposure on `internet`, ungated, in the primary zone alone.

    Why a resource server's row is held to that is declarative/workloads.md §4.
    """
    rows = [held.row if isinstance(held, Held) else held for held in exposure.routes]
    served = [row for row in rows if isinstance(row, Route) and row.internet is not None]
    if len(served) != 1 or served[0].zones != (ZONE_PRIMARY,):
        raise ValueError('a resource server is called at one route on `internet`, in the primary zone alone')
    (row,) = served
    if row.gate is not None:
        raise ValueError(
            f'the resource server at {row.host!r} is gated, and its callers hold a token and no portal session'
        )
    return row


def audience(exposure: Exposure) -> str:
    """Who an access token for the resource server at `exposure` is for: the server's own address, over HTTPS.

    The one spelling of it. The portal writes it into a connector's tokens, and
    the server refuses a token that is for anything else, so both read it here.
    """
    return f'https://{resource_row(exposure).host}.{ZONE_PRIMARY}{MCP_PATH}'


#: The memory service's application, the resource server the agent surfaces
#: call: the key its exposure has in `conventions.routes.EXPOSURES`, and its
#: namespace.
MEMORY_APPLICATION = 'memhub'

#: Who signs a connector in to the memory service: a group of its own and
#: nobody else, since the notes are the operator's private ones and `users` is
#: wider than the operator.
_MEMORY_USERS = (Grant('memory-users', Factor.TWO),)

#: Every agent surface the portal signs in, one row for each connector a person
#: adds. A connector is of the operator's account at the vendor, so one row is
#: every surface that account reaches: Claude's serves chat, Desktop, mobile
#: and Claude Code's cloud sessions alike.
CONNECTORS: tuple[Connector, ...] = (
    Connector(
        'claude',
        MEMORY_APPLICATION,
        redirects=('https://claude.ai/api/mcp/auth_callback',),
        policy=_MEMORY_USERS,
        token_endpoint_auth=TokenEndpointAuth.POST,
    ),
    # The CLI's, which hands the code back to be pasted, then the remote
    # agents'.
    Connector(
        'antigravity',
        MEMORY_APPLICATION,
        redirects=(
            'https://antigravity.google/oauth-callback',
            'https://antigravity.google.com/oauth/callback',
        ),
        policy=_MEMORY_USERS,
        token_endpoint_auth=TokenEndpointAuth.BASIC,
    ),
    Connector(
        'gemini',
        MEMORY_APPLICATION,
        redirects=Redirects.SEALED,
        policy=_MEMORY_USERS,
        token_endpoint_auth=TokenEndpointAuth.POST,
    ),
    # Stable redirect under RFC 9207 issuer identification, which the portal
    # publishes (`authorization_response_iss_parameter_supported`).
    Connector(
        'chatgpt',
        MEMORY_APPLICATION,
        redirects=('https://chatgpt.com/connector_platform_oauth_redirect',),
        policy=_MEMORY_USERS,
        token_endpoint_auth=TokenEndpointAuth.POST,
    ),
)
