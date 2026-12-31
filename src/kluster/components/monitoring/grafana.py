"""Grafana's route, its sign-in and its plugin: what the monitoring component declares from its roll of route rows, its client and the plugin's image.

**Grafana answers at its row's name.** The component is handed a roll of route
rows, each a `Route` of `conventions.routes`, held by the legacy VPS or not,
and declares their routes through `kluster.components.apps.expose`, forwarding
to Grafana's Service (`backend`). The name the roll gives Grafana, its host in
its zone over HTTPS, is the address Grafana renders its own links and its
sign-in redirect from (`address`, `server_values`), so a roll that names two
addresses is refused: Grafana has one. An empty roll declares no route, and
Grafana keeps the chart's default address.

**Grafana signs in through the portal where it is handed a client**
(`PortalClient`): its row of `conventions.sso.CLIENTS`, the portal's issuer,
and the ciphertext of the client's identifier and secret
(`conventions.sealed.GRAFANA_CLIENT`). Grafana reads both values from the
files of that Secret, which its pod mounts (`$__file{…}`), so neither is in
the chart's values, and Reloader rolls its pod when the sealing controller
updates the Secret, since Grafana expands the files once, at its start. What
Grafana holds a setting for is rendered from the row: the scopes, how it
authenticates at the token endpoint and whether it sends a PKCE challenge;
the redirect path and the `groups` scope are needs of Grafana's own
(`GRAFANA_SIGN_IN`, `kluster.components.apps.sign_in`). The roles are read
from the groups (`ROLES`), and a subject none of them holds is refused.
Grafana's generic OAuth logger keeps only its errors while the Grafana the
stack chart installs prints the portal's access token in that logger's warn
lines, a workaround whose boundary and removal condition are at its key in
`sign_in_values`.

A client is refused unless the roll gives Grafana the address the client is
served at (`Client.served`), since the portal sends a browser back under that
address and Grafana sends it under its own. Handed no client, Grafana's values
carry no sign-in and the component reads no sealed value for one.

**Grafana reads the log store through a plugin**, its data source for
VictoriaLogs, which Grafana does not come with. The plugin is an image of its
own, holding nothing else, and Grafana's pod mounts that image as a volume
where Grafana looks for its plugins (`plugin_values`). So a start downloads
no plugin, and what runs is the pin's. Grafana checks the plugin's files
against Grafana Labs' signature at each start, and leaves out a plugin that
does not hold; the image is built from a release that does
(`docker/victorialogs-datasource.Containerfile`). Grafana runs the plugin's
binary as a process of its own, in the same container and within its limits
(`memory.GRAFANA`).

**The plugin's process runs with what that container holds**, the pod's service
account among it, whose role is the chart's and reads every ConfigMap and every
Secret of the cluster. That is accepted under threat-model.md §4 on its second
clause: the actor is a poisoned release (§2.5), and the operator from the same
publisher already holds every Secret of the cluster through its `ClusterRole`.
The dashboards' sidecar needs the ConfigMaps alone, and no value of the chart
takes the Secrets out of the rule while the sidecar runs: `rbac.namespaced`
narrows it to one namespace with both kinds, and `rbac.extraClusterRoleRules`
adds to it (`templates/clusterrole.yaml` and `templates/role.yaml`, grafana
chart 12.7.3). Only a role of our own in its place would.

**Whoever has a role in Grafana reads every line the store holds**, of every
container and of the nodes' kernels: Grafana's open-source release gives a
data source to every member of the organization alike. That is the members of
the groups of `ROLES` whom the portal lets in, with a second factor, by the
groups its own policy for Grafana names (`conventions.sso.CLIENTS`). A line is whatever a program printed, so it can
hold a secret that its program did not keep out of its log. What Grafana can do
at the store beyond reading is held by the store's policy, and not by a role
(`logs.policy_spec`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from types import MappingProxyType

from kluster import conventions
from kluster.components.apps import issuer_aliases
from kluster.components.apps.exposure import Backend
from kluster.components.apps.sign_in import SignIn, refuse_sign_in
from kluster.components.monitoring import memory
from kluster.conventions.routes import Held, Route
from kluster.lib.k8s import Ciphertext
from kluster.lib.versions import ImagePin

__all__ = (
    'GRAFANA_PORT',
    'GRAFANA_SIGN_IN',
    'READER',
    'ROLES',
    'SECRETS_DIR',
    'TOKEN_FILTER_CHART_LINE',
    'GrafanaRoute',
    'PortalClient',
    'address',
    'backend',
    'plugin_values',
    'role_attribute_path',
    'server_values',
    'service',
    'sign_in_values',
    'values',
)

#: A row of the roll: a route by name, held by the legacy VPS or not.
type GrafanaRoute = Route | Held[Route]

#: The port of Grafana's Service, the grafana chart's default
#: (`values.yaml` `service.port`, grafana chart 12.7.3).
GRAFANA_PORT = 80

#: Grafana's pods, as the log store's policy admits them: by the label the
#: grafana chart gives them (`grafana.selectorLabels`, `templates/_helpers.tpl`,
#: grafana chart 12.7.3).
READER = conventions.PolicyPeer(
    conventions.MONITORING_NAMESPACE, MappingProxyType({'app.kubernetes.io/name': 'grafana'})
)

#: Where Grafana looks for the plugins that are not its own, a directory each:
#: the grafana chart's setting (`values.yaml` `grafana.ini.paths.plugins`,
#: grafana chart 12.7.3).
_PLUGINS_DIR = '/var/lib/grafana/plugins'

#: What Grafana's server holds fixed of its sign-in: the path its generic
#: OAuth login sends a browser back to, and the `groups` scope, whose claim
#: its roles are read from (`ROLES`). The scopes it asks for, the token
#: endpoint's authentication and PKCE are settings, rendered from the
#: client's row.
GRAFANA_SIGN_IN = SignIn(paths=('/login/generic_oauth',), scopes=(conventions.sso.Scope.GROUPS,))

#: Grafana's role for a subject, by the first group of these that holds it, as
#: the legacy cluster's Grafana maps them; a subject in none of them is
#: refused (`role_attribute_strict`). Any of these roles reads every
#: container's log (the module's docstring), so a group added here is one
#: whose members may. `GrafanaAdmin` is the server's own
#: administrator, which Grafana assigns from the mapping only where
#: `allow_assign_grafana_admin` is on.
ROLES: tuple[tuple[str, str], ...] = (
    ('admins', 'GrafanaAdmin'),
    ('dev', 'Admin'),
    ('grafana-users', 'Editor'),
)

#: The release line of the stack chart (`kluster.lib.monitoring.vmsingle.STACK_CHART`) whose Grafana,
#: v13.1.1, prints the portal's access token in its generic OAuth logger's warn
#: lines: the line the token filter of `sign_in_values` was read against.
TOKEN_FILTER_CHART_LINE = '0.91'

#: Where Grafana's pod mounts the client's Secret, a file per data key.
SECRETS_DIR = f'/etc/secrets/{conventions.sealed.GRAFANA_CLIENT.name}'

#: The portal's endpoints under its issuer, which Grafana's generic OAuth
#: takes one by one rather than discovering them (Authelia 4.39, "OpenID
#: Connect 1.0", "Endpoint Implementations").
_AUTHORIZATION = '/api/oidc/authorization'
_TOKEN = '/api/oidc/token'
_USERINFO = '/api/oidc/userinfo'

#: How Grafana's generic OAuth sends the client's identifier and secret to
#: the token endpoint (`auth_style`), by the client's row
#: (`pkg/login/social/connectors/common.go` at Grafana v13.1.1).
_AUTH_STYLE = {
    conventions.sso.TokenEndpointAuth.BASIC: 'InHeader',
    conventions.sso.TokenEndpointAuth.POST: 'InParams',
}


@dataclass(frozen=True, kw_only=True)
class PortalClient:
    """Grafana's client of the portal: its row, the portal's issuer, and the ciphertext of the client's values."""

    row: conventions.sso.Client
    """Grafana's row of `conventions.sso.CLIENTS`."""
    issuer: conventions.sso.Issuer
    """The portal's issuer (`conventions.sso.issuer`), whose endpoints Grafana
    calls and whose name its pod reaches at the issuer's addresses."""
    values: Ciphertext
    """The ciphertext the stack holds for `conventions.sealed.GRAFANA_CLIENT`."""


def service(release: str) -> str:
    """The name of Grafana's Service in the stack installed as `release`.

    The grafana chart's `grafana.fullname`, with no override: the release's
    name and the chart's, since the release's does not contain the chart's
    (`templates/_helpers.tpl`, grafana chart 12.7.3).
    """
    chart = 'grafana'
    return release if chart in release else f'{release}-{chart}'


def backend(release: str) -> Backend:
    """What Grafana's routes forward to: its Service, on its port."""
    return Backend(service=service(release), port=GRAFANA_PORT)


def address(routes: Sequence[GrafanaRoute]) -> str | None:
    """Where Grafana answers: the roll's one name, its host in its zone over HTTPS; none for an empty roll.

    Refused where the roll names more than one, by its rows or by a row's
    zones, since Grafana renders its links and its sign-in redirect under one
    address.
    """
    names = sorted(
        {
            f'https://{row.host}.{zone}'
            for row in (it.row if isinstance(it, Held) else it for it in routes)
            for zone in row.zones
        }
    )
    if len(names) > 1:
        raise ValueError(f'Grafana answers at one address, and its route rows name {", ".join(names)}')
    return names[0] if names else None


def server_values(served: str) -> dict[str, object]:
    """Grafana's values for answering at `served`: the name it renders its links under, and its cookies kept to HTTPS."""
    host = served.removeprefix('https://')
    return {'grafana.ini': {'server': {'domain': host, 'root_url': served}, 'security': {'cookie_secure': True}}}


def role_attribute_path() -> str:
    """The JMESPath Grafana reads a subject's role with: the role of the first group of `ROLES` that holds it."""
    return ' || '.join(f"contains(groups[*], '{group}') && '{role}'" for group, role in ROLES)


def sign_in_values(client: PortalClient) -> dict[str, object]:
    """Grafana's values for signing in through the portal with `client`, refused where its row does not meet Grafana's needs.

    The login form is off and the portal's sign-in is the one way in. The
    identifier and secret are read from the client's Secret, mounted at
    `SECRETS_DIR`. Grafana's pod reaches the issuer's name at the issuer's
    addresses (`kluster.components.apps.issuer_aliases`).
    """
    row, issuer = client.row, client.issuer
    refuse_sign_in(row, GRAFANA_SIGN_IN)
    sealed = conventions.sealed.GRAFANA_CLIENT
    client_id, client_secret = sealed.keys
    url = issuer.url.rstrip('/')
    values: dict[str, object] = {
        # Reloader rolls the pod when the sealing controller updates the
        # client's Secret; Grafana expands its files only at its start.
        'annotations': {'reloader.stakater.com/auto': 'true'},
        'grafana.ini': {
            # A workaround for a defect of the Grafana the stack chart installs,
            # v13.1.1. At each sign-in it reads the access token as a JWT,
            # whatever its settings, and the portal's is opaque, so the refusal
            # is a warn line of Grafana's generic OAuth logger,
            # `oauth.generic_oauth`, holding the token whole
            # (`extractFromAccessToken` in `pkg/login/social/connectors/
            # generic_oauth.go`, `retrieveRawJWTPayload` in `social_base.go`);
            # its warn lines on an ID token that is no JWT print the whole token
            # response. The filter keeps that logger's errors and drops its warn
            # lines, the ones that hold no token with them; a refused sign-in is
            # still logged, by `authn.service`. The layer is this key, this
            # comment, `TOKEN_FILTER_CHART_LINE`, the sentence of the module
            # docstring that points here, and the tripwire in
            # `tests/test_monitoring.py`. It goes once the chart installs a
            # Grafana whose error no longer holds the token: v13.1.6 on the 13.1
            # line, v13.2.2 on the 13.2 line, any release from 13.3.
            'log': {'filters': 'oauth.generic_oauth:error'},
            'auth': {'disable_login_form': True},
            'auth.generic_oauth': {
                'enabled': True,
                'name': 'Authelia',
                'client_id': f'$__file{{{SECRETS_DIR}/{client_id}}}',
                'client_secret': f'$__file{{{SECRETS_DIR}/{client_secret}}}',
                'scopes': ' '.join(scope.value for scope in row.scopes),
                'auth_url': f'{url}{_AUTHORIZATION}',
                'token_url': f'{url}{_TOKEN}',
                'api_url': f'{url}{_USERINFO}',
                'auth_style': _AUTH_STYLE[row.token_endpoint_auth],
                'use_pkce': row.pkce,
                'use_refresh_token': conventions.sso.Scope.OFFLINE_ACCESS in row.scopes,
                'login_attribute_path': 'preferred_username',
                'name_attribute_path': 'name',
                'groups_attribute_path': 'groups',
                'role_attribute_path': role_attribute_path(),
                'role_attribute_strict': True,
                'allow_assign_grafana_admin': True,
                'auto_login': True,
            },
        },
        'extraSecretMounts': [
            {
                'name': sealed.name,
                'secretName': sealed.name,
                'mountPath': SECRETS_DIR,
                'readOnly': True,
                'optional': False,
            }
        ],
    }
    if aliases := issuer_aliases(issuer):
        values['hostAliases'] = [{'ip': alias.ip, 'hostnames': alias.hostnames} for alias in aliases]
    return values


def plugin_values(image: ImagePin) -> dict[str, object]:
    """Grafana's values for the plugin in `image`: the image as a read-only volume, mounted as Grafana's directory of plugins.

    An image volume holds the image's files as they are, with nothing run to
    put them there. Grafana runs the plugin's binary from it, which the
    volume allows: containerd mounts it read-only and not `noexec`
    (`internal/cri/server/container_image_mount.go` at v2.2.10).
    """
    name = 'plugins'
    return {
        # The one of the chart's lists of volumes that takes any kind of source.
        'extraContainerVolumes': [{'name': name, 'image': {'reference': str(image), 'pullPolicy': 'IfNotPresent'}}],
        'extraVolumeMounts': [{'name': name, 'mountPath': _PLUGINS_DIR, 'readOnly': True}],
    }


def values(routes: Sequence[GrafanaRoute], client: PortalClient | None) -> dict[str, object]:
    """Grafana's values from its roll and its client: its address where the roll gives one, its sign-in where it is handed a client.

    Empty for an empty roll and no client, so Grafana is then installed at
    the chart's values and the component's alone. A client is refused unless
    the roll gives Grafana the address the client is served at.
    """
    served = address(routes)
    if client is not None and served != client.row.served:
        raise ValueError(
            f'Grafana is handed the client {client.row.name!r}, served at {client.row.served}, and its route rows '
            f'give it {served or "no address"}, so the portal would send a browser back where Grafana does not answer'
        )
    found = {} if served is None else server_values(served)
    return found if client is None else memory.merged(found, sign_in_values(client))
