"""qui: the torrents' page, beside the torrent server it is the page of (declarative/workloads.md §4).

qui lists and changes the server's torrents through the server's API, and
signs a person in through the portal: it is the client `qbittorrent` of
`conventions.sso.CLIENTS`, whose policy says who that is. The name's one path
that is not its own, the server's API, is the server's part of the same row
(`kluster.components.apps.qbittorrent`).

**What it answers with no session** is its page's files, its health, the
description of its API, and its sign-in. Everything else it refuses, its event
stream among it. Two things stand open by a key of their own beside the
session, its API and `/proxy/<key>`, which is the server's whole API: a key of
either exists once somebody signed in has made it, and goes with the pod.

**It keeps nothing.** Its state is a database in an empty directory, which an
init container makes at each start of the pod (`templates/set-up.sh`): one
local account, and the server, with its API key. So a new pod ends every
session, and with them that of a person who has left the client's group, and
forgets each change made on the page to qui itself.

**The local account is the program's alone** (`ACCOUNT`): qui takes its first
state through its API, and its API from somebody signed in. Its password is
drawn by the program. The sign-in page shows no field for it, which
`QUI__OIDC_DISABLE_BUILT_IN_LOGIN` turns off, and `/api/auth/login` takes it
all the same. qui takes five wrong passwords at once and then five a minute,
counted for everybody together, and refuses the right one while they are
spent, so whoever guesses there can hold the account off and no sign-in
through the portal.

**It tells a hard link by the seeding tree**, which it mounts read-only at the
path the server reports each file under, as seedwatch does: what the server
links into the library has more names than the torrents give it. So nothing it
is asked to do on disk changes a file there.

**It starts without the server and without the portal**, and tries each again.
"""

from __future__ import annotations

from collections.abc import Mapping

import pulumi
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.components.apps import declared_constraints, issuer_aliases, storage
from kluster.components.apps.pod import pod
from kluster.components.apps.qbittorrent.seedwatch import API_KEY_VARIABLE, DOWNLOADS
from kluster.components.apps.sign_in import SignIn, refuse_sign_in
from kluster.components.apps.startup import Store
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Cpu,
    Estimate,
    Memory,
    Resources,
    immutable_config_map,
    restricted_container,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('ACCOUNT', 'LABELS', 'NAME', 'PORT', 'USER', 'Qui')

#: The application's name: its Deployment and its Service, in the server's
#: namespace.
NAME = 'qui'

#: The labels its pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port it serves its page and its API on, qui's default, which its
#: environment states and its Service forwards to.
PORT = 7476

#: The user and group it runs as. The image starts as root and runs as
#: whoever the pod names.
USER = 1000

#: Its one local account, which the init container makes.
ACCOUNT = 'rules'

#: Where its state is: its configuration, which it writes itself, and its
#: database.
_STATE = '/state'

#: Where the init container's script is mounted.
_RENDERED = '/rendered'
_SET_UP = 'set-up.sh'

#: The keys of its Secret: the local account's password, and what the portal
#: knows the client by.
_ACCOUNT_PASSWORD = 'account-password'
_CLIENT_SECRET = 'client-secret'

#: What qui holds fixed of its sign-in (`internal/api/handlers/oidc.go` at
#: v1.40.0): the path it is sent back to, under the address it is given, and
#: the scopes. It sends a PKCE challenge wherever the issuer says it takes
#: one, and proves itself by Basic where the issuer takes it, and in the
#: request's body where it does not.
_SIGN_IN = SignIn(
    paths=('/api/auth/oidc/callback',),
    scopes=(conventions.sso.Scope.OPENID, conventions.sso.Scope.PROFILE, conventions.sso.Scope.EMAIL),
)

_BASIS = Estimate('measured below')

_RESOURCES = Resources(Memory(request=128, limit=512), Cpu(request=20, limit=1000), _BASIS)
_SET_UP_RESOURCES = Resources(Memory(request=64, limit=256), Cpu(request=20, limit=1000), _BASIS)


def _value(name: str, value: pulumi.Input[str]) -> k8s.core.v1.EnvVarArgs:
    return k8s.core.v1.EnvVarArgs(name=name, value=value)


class Qui(Component, pulumi_type='kluster:apps:Qui'):
    """qui's Deployment and Service, its local account and its mount of the seeding tree, in the torrent server's namespace.

    `namespace` is the namespace the server's component declared, and
    `namespace_name` its name as declared; `server` the server, whose Service
    it calls the API at by name, and `api_key` the Secret's key that holds the
    server's API key; `server_tree` where the server keeps the export, so that
    the seeding tree is mounted at the path the server reports its files
    under. `client` is its row of `conventions.sso.CLIENTS`, `client_secret`
    what the portal's component drew for it, and `issuer` the portal's;
    `image` its pin. The component that declares this one exposes its Service.
    """

    account: random.RandomPassword
    secret: k8s.core.v1.Secret
    downloads: storage.NasClaim
    set_up: k8s.core.v1.ConfigMap
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        namespace: ApplicationNamespace,
        namespace_name: str,
        server: Store,
        api_key: k8s.core.v1.SecretKeySelectorArgs,
        server_tree: str,
        client: conventions.sso.Client,
        client_secret: pulumi.Input[str],
        issuer: conventions.sso.Issuer,
        image: ImagePin,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        refuse_sign_in(client, _SIGN_IN)
        super().__init__(name, opts=opts)

        self.constraints = declared_constraints(None, namespace)
        self.tree = f'{server_tree}/{DOWNLOADS}'
        # Read off the namespace, so each object in it waits for it; the claim
        # takes the plain name, and waits for it through opts.
        in_namespace_name = namespace.namespace.metadata.name

        self.account = random.RandomPassword(
            f'{name}-account',
            length=48,
            # The script writes it into a JSON string and a line as it is.
            special=False,
            opts=self.child_opts(),
        )
        self.secret = k8s.core.v1.Secret(
            f'{name}-secrets',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=in_namespace_name),
            immutable=True,
            string_data={_ACCOUNT_PASSWORD: self.account.result, _CLIENT_SECRET: client_secret},
            opts=self.child_opts(),
        )
        self.downloads = storage.nas_claim(
            f'{name}-downloads',
            f'{NAME}-downloads',
            DOWNLOADS,
            namespace=namespace_name,
            read_only=True,
            opts=self.child_opts(depends_on=[namespace.namespace]),
        )
        self.set_up = immutable_config_map(
            f'{name}-set-up',
            namespace=in_namespace_name,
            data={_SET_UP: templates.load(__package__ or '', f'templates/{_SET_UP}')},
            opts=self.child_opts(),
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=in_namespace_name,
                # Reloader rolls the pod when the server's API key changes: it
                # is written into the state at the pod's start alone.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=self._pod(image, server, api_key, client, issuer),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=in_namespace_name),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=PORT, target_port='http', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _from_secret(self, variable: str, key: str) -> k8s.core.v1.EnvVarArgs:
        return k8s.core.v1.EnvVarArgs(
            name=variable,
            value_from=k8s.core.v1.EnvVarSourceArgs(
                secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=self.secret.metadata.name, key=key)
            ),
        )

    def _pod(
        self,
        image: ImagePin,
        server: Store,
        api_key: k8s.core.v1.SecretKeySelectorArgs,
        client: conventions.sso.Client,
        issuer: conventions.sso.Issuer,
    ) -> k8s.core.v1.PodTemplateSpecArgs:
        state = k8s.core.v1.VolumeMountArgs(name='state', mount_path=_STATE)
        common = [
            _value('QUI__PORT', str(PORT)),
            # The pin is what moves it.
            _value('QUI__CHECK_FOR_UPDATES', 'false'),
        ]
        set_up = k8s.core.v1.ContainerArgs(
            name='set-up',
            image=str(image),
            command=['sh', f'{_RENDERED}/{_SET_UP}'],
            env=[
                *common,
                _value('QUI__HOST', '127.0.0.1'),
                _value('QUI__LOG_LEVEL', 'WARN'),
                _value('STATE', _STATE),
                _value('ACCOUNT', ACCOUNT),
                self._from_secret('ACCOUNT_PASSWORD', _ACCOUNT_PASSWORD),
                _value('SERVER_NAME', server.host),
                _value('SERVER_URL', pulumi.Output.format('http://{0}:{1}', server.host, server.port)),
                k8s.core.v1.EnvVarArgs(
                    name=API_KEY_VARIABLE, value_from=k8s.core.v1.EnvVarSourceArgs(secret_key_ref=api_key)
                ),
            ],
            resources=_SET_UP_RESOURCES.requirements(),
            security_context=restricted_container(),
            volume_mounts=[
                state,
                k8s.core.v1.VolumeMountArgs(name='rendered', mount_path=_RENDERED, read_only=True),
            ],
        )
        serving = k8s.core.v1.ContainerArgs(
            name=NAME,
            image=str(image),
            command=['qui', 'serve', '--config-dir', _STATE],
            env=[
                *common,
                _value('QUI__HOST', '0.0.0.0'),
                # qui's default level is `DEBUG`, several lines to a request.
                _value('QUI__LOG_LEVEL', 'INFO'),
                _value('QUI__OIDC_ENABLED', 'true'),
                _value('QUI__OIDC_ISSUER', issuer.url),
                _value('QUI__OIDC_CLIENT_ID', client.name),
                self._from_secret('QUI__OIDC_CLIENT_SECRET', _CLIENT_SECRET),
                _value('QUI__OIDC_REDIRECT_URL', f'{client.served}{_SIGN_IN.paths[0]}'),
                _value('QUI__OIDC_DISABLE_BUILT_IN_LOGIN', 'true'),
            ],
            ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
            readiness_probe=k8s.core.v1.ProbeArgs(
                http_get=k8s.core.v1.HTTPGetActionArgs(path='/healthz/readiness', port='http'), period_seconds=10
            ),
            liveness_probe=k8s.core.v1.ProbeArgs(
                http_get=k8s.core.v1.HTTPGetActionArgs(path='/healthz/liveness', port='http'),
                period_seconds=60,
                timeout_seconds=10,
            ),
            resources=_RESOURCES.requirements(),
            security_context=restricted_container(),
            volume_mounts=[
                state,
                k8s.core.v1.VolumeMountArgs(name='tmp', mount_path='/tmp'),
                k8s.core.v1.VolumeMountArgs(name='downloads', mount_path=self.tree),
            ],
        )
        return pod(
            self.constraints,
            labels=LABELS,
            user=USER,
            enable_service_links=False,
            host_aliases=issuer_aliases(issuer),
            init_containers=[set_up],
            containers=[serving],
            volumes={
                'state': k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='512Mi'),
                # A torrent's file sent to the page is staged here where it is
                # large.
                'tmp': k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='64Mi'),
                'rendered': self.set_up,
                'downloads': self.downloads,
            },
        )
