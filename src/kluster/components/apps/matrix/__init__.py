"""The Matrix homeserver: continuwuity, signing its users in through the portal (rfc-008 §5.3).

One server, with its database and media store on one claim, `PRECIOUS` and
protected. It declares nothing that holds it to a site, so the scheduler
places it (`kluster.lib.k8s.UNCONSTRAINED`); the claim keeps it to the claim's
node once bound, and it writes in the claim's blockio class. An account comes
into being only through the portal's sign-in: continuwuity provisions one for
whoever the portal lets through, so the client's policy in
`conventions.sso.CLIENTS` is the one gate on who has one. Its route carries no
gate, since federation and the sign-in flow reach the server without the
portal's session, which holds of every client's host (`conventions.sso`).

**The server name is the apex** (`SERVER_NAME`), and the homeserver answers at
its client's host. The apex's `/.well-known/matrix/server` and
`/.well-known/matrix/client` delegate to it; they are the blog's to serve
(declarative/workloads.md §4), and say what `delegation` returns. Federation
therefore arrives on 443, through the same route as a Matrix client.

**The client is the census's row**, handed in by the program. The address the
homeserver answers at is the row's (`Client.served`), and the scopes the
server asks for are the row's. What the row has to agree with is the server's
own (`_SIGN_IN`): the address it sends a browser back to, which continuwuity
builds from its base URL and holds no setting for; how it authenticates at the
token endpoint; and the claim it takes the localpart from. A row that disagrees
on any of them is refused (`kluster.components.apps.sign_in`). The client's
identifier and secret are the legacy Secret's ciphertext, ported as it is
(`OIDC`), sealed namespace-wide to `NAMESPACE`, which is why the namespace is
the legacy one: the identifier reaches the server as an environment variable,
and the secret as a file (`client_secret_file`). Nothing secret is in the
configuration, which is a ConfigMap.

**The server starts after the portal** (`kluster.components.apps.startup`).
It fetches the portal's discovery document from `issuer` at every start, and
then the key set the document names, and exits when either fails
(`src/service/oidc/mod.rs` and `src/service/manager.rs` upstream, at v26.11.1).
So a pod that starts during a portal outage waits, and keeps the homeserver
and its federation down until the portal answers.

**A release can move the database to a newer schema, which it does as it
first starts, and a release before it then refuses the database**
(`src/service/migrations.rs` upstream). So a revert of the pin alone leaves
the server down, and the way back is the claim made again from a copy taken
ahead of the deploy (operations.md §3.8). A start that is killed on the way
goes on at the next one.

**It takes the address of a client from the proxy's header**
(`accepted_ip_sources`), which its limit on requests without a session counts
by. It believes the header from whoever sends it, so a client that reaches the
Gateway around the proxy names any address it likes, and escapes the limit.
Nothing else is granted by an address.

**Its first start on a restored claim does nothing about its peers.** The
server keeps one count in its database (`src/service/globals/data.rs`
upstream, at v26.11.1): a client's sync token is a value of it, and so is the
ID of each message to a device of another server. A restored server counts on
from its copy's value. So a client that is ahead of it is never sent what the
server wrote before the client came back, and the to-device messages among
that, room keys included, are deleted unsent; and another server drops a
message to a device whose ID it had from the lost server, for as long as it
remembers that ID, a week for a Synapse. continuwuity has no command that
sets the count. A device whose session was renewed since the copy is signed
out besides. What a user then does is operations.md §3.8.

The image is built from scratch and names no user, so the pod states a
numeric one, as `restricted` requires (rfc-008 §10.2). It writes nothing
outside its claim, so its root filesystem is read-only. It sends no mail.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from urllib.parse import urlsplit

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, declared_constraints, expose, issuer_aliases
from kluster.components.apps.pod import pod
from kluster.components.apps.sign_in import SignIn, refuse_sign_in
from kluster.components.apps.startup import SignInPortal, starts_after
from kluster.components.apps.storage import Claim, backed, claim
from kluster.components.cilium import InternetPoolMembers
from kluster.conventions.routes import Exposure
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Constraints,
    Cpu,
    Measured,
    Memory,
    NodeClass,
    PortedSecret,
    Resources,
    Start,
    application_namespace,
    immutable_config_map,
    restricted_container,
    sealed_value,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'ADMINS',
    'CONFIGURATION',
    'DATA',
    'LABELS',
    'MATRIX_USER',
    'NAME',
    'NAMESPACE',
    'OIDC',
    'PORT',
    'REDIRECT_PATH',
    'SERVER_NAME',
    'Matrix',
    'delegation',
    'server_configuration',
)

#: The application's name: its Deployment, its Service and its configuration.
NAME = 'matrix'

#: The legacy homeserver's namespace, which the ported client Secret is sealed
#: to (declarative/workloads.md §5) and whose backups
#: `conventions.backup.BACKED_NAMESPACES` names.
NAMESPACE = 'matrix'

#: The labels its pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port the server listens on, which its Service forwards on unchanged.
#: Above 1024, so a user that is not root binds it with no capability.
PORT = 8008

#: The user and group the server runs as, and so the owner of everything on
#: its claim, which the claim's movers read as. The image is built from
#: scratch and owns no file to anyone, so any user that is not root serves.
MATRIX_USER = 1000

#: The domain in every user ID and every event the server has signed, which
#: federated servers have stored: changing it is a new server, not a rename.
SERVER_NAME = conventions.ZONE_PRIMARY

#: The localparts of the server's administrators, each the username the
#: portal knows, since the localpart is read from its claim.
ADMINS = ('aetf',)

#: The legacy Secret whose ciphertext is ported as it is: the client's
#: identifier, then its secret. The program reads it with
#: `kluster.lib.k8s.sealed_ciphertext` (declarative/workloads.md §5).
OIDC = PortedSecret(name='matrix', namespace=NAMESPACE, keys=('oidc_client_id', 'oidc_client_secret'))
_OIDC_ID, _OIDC_SECRET_KEY = OIDC.keys

#: The path continuwuity sends a browser back to after the portal's sign-in,
#: under its base URL (`src/service/oidc/mod.rs` upstream, the route prefix
#: `/_continuwuity` and `/oidc/complete`). The server holds no setting for it.
REDIRECT_PATH = '/_continuwuity/oidc/complete'

#: The claims the server reads from the ID token. The localpart fails a
#: sign-in where it is missing, since the server asks for none; the email and
#: the display name are taken where they are present.
_LOCALPART_CLAIM = conventions.sso.Claim.PREFERRED_USERNAME
_EMAIL_CLAIM = conventions.sso.Claim.EMAIL
_DISPLAYNAME_CLAIM = conventions.sso.Claim.NAME

#: What the server holds fixed of its sign-in: the path above; HTTP Basic at
#: the token endpoint, the default of its OpenID Connect library, which
#: `src/service/oidc/mod.rs` upstream never overrides and its configuration
#: holds no setting for; and the localpart's claim in the ID token.
_SIGN_IN = SignIn(
    paths=(REDIRECT_PATH,),
    token_endpoint_auth=conventions.sso.TokenEndpointAuth.BASIC,
    id_token=(_LOCALPART_CLAIM,),
)

#: Where the configuration is mounted, which `CONTINUWUITY_CONFIG` names.
CONFIGURATION = '/etc/continuwuity/continuwuity.toml'

#: Where the client's secret is mounted, the file the configuration names.
_SECRET_DIRECTORY = '/etc/continuwuity/oidc'

#: Where the claim is mounted: the database and the media store.
DATA = '/data'

#: The claim's base name, and its size in GiB, which its node's pool reserves
#: whole. Three things share it:
#:
#: - The database's write-ahead logs, up to 1.5 GiB however small the database
#:   is. continuwuity has RocksDB keep the logs it is done with, in `archive/`
#:   beside its tables, until they pass 1 GiB, and flush what holds the live
#:   ones once those pass 512 MiB.
#: - The database's tables. RocksDB writes a compaction's new tables before it
#:   drops the old: by itself some tens of MiB at a time, or a small column
#:   whole. A release that rewrites every event leaves the old ones until a
#:   compaction drops them. Either way the room it takes is at most the tables
#:   once more.
#: - The media store, which keeps a copy of what federated rooms post, and so
#:   is what grows.
#:
#: So the claim holds the logs at their bound, and 3.5 GiB of media and of
#: tables counted twice.
_CLAIM = 'data'
_CLAIM_GIB = 5

#: The file the configuration lands under in its ConfigMap.
_CONFIG_FILE = 'continuwuity.toml'

#: The environment variable the server reads the client's identifier from, as
#: its configuration's `global.oauth.oidc.client_id` (figment's `Env`, which
#: continuwuity reads `CONTINUWUITY_` variables with, splits a name at `__`).
#: The value is quoted, so figment reads it as a string whatever it holds.
_CLIENT_ID_VARIABLE = 'CONTINUWUITY_OAUTH__OIDC__CLIENT_ID'
_CLIENT_ID_RAW = 'OIDC_CLIENT_ID'


def _homeserver(client: conventions.sso.Client) -> str:
    """The name the homeserver answers at: its client's served address, without its scheme."""
    return urlsplit(client.served).netloc


def delegation(client: conventions.sso.Client) -> Mapping[str, str]:
    """The apex's two delegation documents, by their path under the apex, as the blog serves them.

    `server` names the homeserver on 443, where federation arrives through
    the same route a Matrix client takes, and `client` names it to a Matrix
    client. Both are JSON, which a browser's Matrix client reads across
    origins, so they are served with `Access-Control-Allow-Origin: *` (the
    Matrix client-server API, "Server Discovery").
    """
    homeserver = _homeserver(client)
    return {
        '/.well-known/matrix/server': json.dumps({'m.server': f'{homeserver}:443'}),
        '/.well-known/matrix/client': json.dumps({'m.homeserver': {'base_url': client.served}}),
    }


def server_configuration(client: conventions.sso.Client, *, issuer: str) -> str:
    """continuwuity's configuration, rendered for `client`, signing in at the portal whose issuer is `issuer`.

    The scopes it asks for beside `openid`, which it always asks for, are the
    row's; the claims it reads are its own. A row the server cannot sign in
    through is refused (`_SIGN_IN`).
    """
    refuse_sign_in(client, _SIGN_IN)
    homeserver = _homeserver(client)
    return templates.render(
        'kluster.components.apps.matrix',
        'templates/continuwuity.toml.j2',
        server_name=SERVER_NAME,
        port=PORT,
        database=DATA,
        admins=tuple(f'@{localpart}:{SERVER_NAME}' for localpart in ADMINS),
        base_url=client.served,
        federation=f'{homeserver}:443',
        issuer=issuer,
        secret_file=f'{_SECRET_DIRECTORY}/{_OIDC_SECRET_KEY}',
        scopes=tuple(scope.value for scope in client.scopes if scope is not conventions.sso.Scope.OPENID),
        localpart_claim=_LOCALPART_CLAIM.value,
        email_claim=_EMAIL_CLAIM.value,
        displayname_claim=_DISPLAYNAME_CLAIM.value,
    )


def _server(
    constraints: Constraints,
    image: ImagePin,
    config: k8s.core.v1.ConfigMap,
    oidc_secret: pulumi.Input[str],
    data: Claim,
    portal: SignInPortal,
) -> k8s.core.v1.PodTemplateSpecArgs:
    """The server's pod, started after the portal: continuwuity, reading its configuration, the client's secret and its claim, reaching the issuer at its alias."""
    probe = k8s.core.v1.HTTPGetActionArgs(path='/_matrix/federation/v1/version', port='http')
    container = k8s.core.v1.ContainerArgs(
        name=NAME,
        image=str(image),
        ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
        env=[
            k8s.core.v1.EnvVarArgs(name='CONTINUWUITY_CONFIG', value=CONFIGURATION),
            k8s.core.v1.EnvVarArgs(
                name=_CLIENT_ID_RAW,
                value_from=k8s.core.v1.EnvVarSourceArgs(
                    secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=oidc_secret, key=_OIDC_ID)
                ),
            ),
            # The kubelet expands a variable defined above it in the list.
            k8s.core.v1.EnvVarArgs(name=_CLIENT_ID_VARIABLE, value=f'"$({_CLIENT_ID_RAW})"'),
        ],
        # A first start after an upgrade can migrate and compact the database
        # for minutes before the server answers.
        startup_probe=k8s.core.v1.ProbeArgs(http_get=probe, period_seconds=5, failure_threshold=120),
        readiness_probe=k8s.core.v1.ProbeArgs(http_get=probe, period_seconds=10),
        # continuwuity sizes its caches from the CPUs in its affinity mask,
        # read once at start, which is every CPU of the node whatever the CPU
        # limit: the database's cache is 128 MiB and 64 more per CPU, 1152 MiB
        # on the worker and 256 on a control plane, and its other caches scale
        # by CPUs too. A cache fills only with what the server reads, and the
        # database is tens of MB, so its working set is the shape of its need:
        # the request is its peak over the soak. The memory limit is for the
        # first start of a release that reads every event, as its reason says,
        # and leaves the caches room to grow with the database.
        # Its CPU is a few millicores, and the limit is for a start that
        # migrates or compacts the database within the startup probe's ten
        # minutes.
        resources=Resources(
            Memory(
                request=80,
                limit=1024,
                reason=(
                    'its reading holds no first start of a release that reads every event of the database, which '
                    'holds them in memory: that of 26.11.1 took 600 MiB of its own over 230,000 events in 119 MiB '
                    'of tables, and under 512 MiB it was killed after it had answered, and the server came through '
                    'only at the start after that'
                ),
            ),
            # Raising this changes no cache: they follow the node's CPUs.
            Cpu(request=10, limit=1000),
            Measured(
                working_set=79.5,
                memory_limit=512,
                cpu=0.0068,
                cpu_limit=1000,
                throttled=0,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window='2026-12-06 08:17Z to 2026-12-09 08:17Z',
                source="this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`",
                start=Start.bounded(
                    binary=93.6,
                    heap=67.9,
                    cpu_limit=1000,
                    seconds=5,
                    nodes=(NodeClass.WORKER,),
                    window=595,
                    source='the start on the worker at 2026-12-10 13:33Z',
                ),
                note=(
                    'it was read on the worker, where its claim held it. A claim made afresh binds where the pod '
                    'is next placed, which may be a control plane, where no reading covers its CPU and its 1000m '
                    'limit is half the two cores. It restarted twice in one pod over the window, each time exiting '
                    'with code 1, neither a kill for memory'
                ),
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='config', mount_path=CONFIGURATION, sub_path=_CONFIG_FILE, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='oidc', mount_path=_SECRET_DIRECTORY, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='data', mount_path=DATA),
        ],
    )
    return pod(
        constraints,
        labels=LABELS,
        enable_service_links=False,
        host_aliases=issuer_aliases(portal.issuer),
        init_containers=starts_after(portal),
        containers=[container],
        volumes={
            'config': config,
            'oidc': k8s.core.v1.SecretVolumeSourceArgs(
                secret_name=oidc_secret,
                items=[k8s.core.v1.KeyToPathArgs(key=_OIDC_SECRET_KEY, path=_OIDC_SECRET_KEY)],
                # The file is the pod's group's to read alone.
                default_mode=0o440,
            ),
            'data': data,
        },
    )


# -- the component ---------------------------------------------------------------


class Matrix(Component, pulumi_type='kluster:apps:Matrix'):
    """The homeserver's namespace, its client Secret, its configuration and claim, its Deployment and Service, and what its exposure derives.

    `exposure` is its row of the route census and `client` its row of the
    single sign-on census; `portal` is the portal its pod starts after, whose
    issuer's URL the server discovers the portal's endpoints from and whose
    issuer's name the pod reaches at the issuer's addresses
    (`issuer_aliases`). `image` is the pin it runs.
    `oidc` is the ciphertext `kluster.lib.k8s.sealed_ciphertext` reads for the
    ported client Secret, `OIDC`, and `writer_key` the ciphertext of the
    namespace's sealed writer key, which the claim's backups carry. `fronts` is
    what the program read for `expose`. The providers arrive in `opts`: the
    Kubernetes provider for the cluster's objects and the Cloudflare one for
    its record.
    """

    namespace: ApplicationNamespace
    oidc: crds.bitnami.v1alpha1.SealedSecret
    config: k8s.core.v1.ConfigMap
    data: Claim
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        client: conventions.sso.Client,
        portal: SignInPortal,
        image: ImagePin,
        oidc: Ciphertext,
        writer_key: Ciphertext,
        fronts: InternetPoolMembers,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        configuration = server_configuration(client, issuer=portal.issuer.url)
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAMESPACE, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it.
        namespace = self.namespace.namespace.metadata.name
        # A value or a claim names its namespace as a string, so its object
        # waits for it here.
        behind = self.child_opts(depends_on=[self.namespace.namespace])

        self.oidc = sealed_value(f'{name}-oidc', OIDC, ciphertext=oidc, opts=behind)
        # The server reads its configuration at its start.
        self.config = immutable_config_map(
            name, namespace=namespace, data={_CONFIG_FILE: configuration}, opts=self.child_opts()
        )
        self.data = claim(
            f'{name}-data',
            _CLAIM,
            _CLAIM_GIB,
            backed(conventions.PRECIOUS, writer_key),
            namespace=NAMESPACE,
            uid=MATRIX_USER,
            generation=1,
            protect=True,
            opts=behind,
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pod when the sealing controller updates the
                # client's Secret; the server reads it only at its start.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # One server owns the database: a second pod beside the old
                # one would open it too.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=_server(self.constraints, image, self.config, self.oidc.metadata.name, self.data, portal),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=PORT, target_port='http', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=Backend(service=self.service.metadata.name, port=PORT),
            selector=None,
            fronts=fronts,
            opts=self.child_opts(),
        )

        self.register_outputs({})
