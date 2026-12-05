"""SplitPro, the expense splitter, signing its users in through the portal (rfc-008 §5.3).

One server, and beside it its database, one CNPG instance
(`kluster.components.apps.database`), which archives to the backup bucket.
Receipts are kept on a claim of their own, backed up as `PRECIOUS`
(Aetf/kluster-ops#883). It declares nothing that holds it to a site, so the
scheduler places the server and the instance (`kluster.lib.k8s.UNCONSTRAINED`);
each is kept to its claim's node once bound, and writes in the claim's blockio
class.

**The portal is the only way in.** The server signs in through the client the
program hands it, its row of `conventions.sso.CLIENTS`, and registers no other
provider: with no mail server configured, NextAuth registers no sign-in by
mail link, so the client's policy is the one gate on who signs in. A person
added to an expense by address gets a placeholder account, which their first
sign-in takes over (`OIDC_ALLOW_DANGEROUS_EMAIL_LINKING`); the portal is the
only provider and the addresses are its own, so no one can claim another's.
Its route carries no gate, since the sign-in flow returns to the server without
the portal's session, which holds of every client's host (`conventions.sso`).

**What the row has to agree with is the server's own** (`_SIGN_IN`), and a row
that disagrees is refused (`kluster.components.apps.sign_in`): the address it
sends a browser back to, which NextAuth derives from the provider's name; the
scopes it asks for, which are fixed; how it authenticates at the token
endpoint; no PKCE challenge, which it never sends; and the email in the ID
token, since NextAuth builds the profile from the ID token alone and the email
is the only key it matches people by. Its own address, `NEXTAUTH_URL`, is the
row's (`Client.served`). The client's identifier and secret, with the
session secret, are the legacy Secret's ciphertext, ported as it is (`AUTH`),
sealed namespace-wide to `NAMESPACE`, which is why the namespace is the legacy
one.

The image names no user, so the pod states a numeric one, as `restricted`
requires (rfc-008 §10.2): the image's own `node`. Its root filesystem is
read-only, and the server writes to its receipts' claim and to two empty
directories: Next.js's image cache, and `/tmp`, where each upload is staged
before it is resized into the receipts. It sends no mail.

**The land recovers the database from the legacy store** (`RECOVERY_KEY`), a
migration layer of the component's own, described where it is declared below.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, Fronts, declared_constraints, expose, issuer_aliases
from kluster.components.apps.database import API_CLIENTS, Drill, Recovery, database
from kluster.components.apps.sign_in import SignIn, refuse_sign_in
from kluster.components.apps.storage import Claim, SpotRestoreImages, backed, claim
from kluster.conventions.routes import Exposure
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Cpu,
    Legacy,
    LegacyNode,
    Memory,
    PortedSecret,
    Resources,
    application_namespace,
    restricted_container,
    restricted_pod,
    sealed_value,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'APPLICATION_SQL',
    'AUTH',
    'DATABASE',
    'DBNAME',
    'LABELS',
    'NAME',
    'NAMESPACE',
    'OIDC_NAME',
    'PORT',
    'RECOVERY_KEY',
    'REDIRECT_PATH',
    'SPLITPRO_USER',
    'SplitPro',
)

#: The application's name: its Deployment and its Service.
NAME = 'splitpro'

#: The legacy namespace, which the ported Secrets are sealed to
#: (declarative/workloads.md §5) and whose backups
#: `conventions.backup.BACKED_NAMESPACES` names.
NAMESPACE = 'splitpro'

#: The labels its pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port the server listens on, which its Service forwards on unchanged.
PORT = 3000

#: The user and group the server runs as: the image's `node`, and so the
#: owner of every receipt, which the claim's movers read as.
SPLITPRO_USER = 1000

#: The legacy Secret whose ciphertext is ported as it is: the session secret,
#: then the client's identifier and its secret. The program reads it with
#: `kluster.lib.k8s.sealed_ciphertext` (declarative/workloads.md §5).
AUTH = PortedSecret(
    name='splitpro-auth', namespace=NAMESPACE, keys=('nextauth_secret', 'oidc_client_id', 'oidc_client_secret')
)
_SESSION_SECRET, _CLIENT_ID, _CLIENT_SECRET = AUTH.keys

#: The provider's name, which NextAuth lowercases into its identifier and so
#: into the path it sends a browser back to.
OIDC_NAME = 'authelia'

#: The path NextAuth sends a browser back to after the portal's sign-in,
#: under the server's own URL, derived from the provider's identifier.
REDIRECT_PATH = f'/api/auth/callback/{OIDC_NAME.lower()}'

#: What the server holds fixed of its sign-in, each written into SplitPro's
#: provider (`src/server/auth.ts` upstream) with no setting for it: the path
#: above; the scopes it asks for; HTTP Basic at the token endpoint, the default
#: of `openid-client`, which NextAuth's provider leaves alone; no PKCE
#: challenge, which the provider never asks for; and the email, the claim it
#: matches people by, read from the ID token alone, since the provider sets
#: `idToken: true` and never asks the userinfo endpoint.
_SIGN_IN = SignIn(
    paths=(REDIRECT_PATH,),
    scopes=(conventions.sso.Scope.OPENID, conventions.sso.Scope.EMAIL, conventions.sso.Scope.PROFILE),
    token_endpoint_auth=conventions.sso.TokenEndpointAuth.BASIC,
    pkce=False,
    id_token=(conventions.sso.Claim.EMAIL,),
)

#: The database's `Cluster`, which its Services and the Secret CloudNativePG
#: generates for its owner are named after.
DATABASE = 'splitpro-db'

#: The application's database and its owner, under the names the legacy
#: cluster's carry.
DBNAME = 'app'

#: The claim's size in GiB. The database is 16 MB; the claim holds its WAL
#: beside it, which the archive drains.
_DATABASE_GIB = 2

#: The land's generation: how many times the land was retried after a revert
#: (rfc-008 §3.6). The database's archive and the receipts' repository both
#: start apart under each one, since a revert deletes both declarations and a
#: retry declares both again.
_LAND_GENERATION = 0

#: The table the restore drill counts, which SplitPro's first migration
#: creates and every database in use holds rows in.
_DRILL_TABLE = 'Expense'

#: `pg_cron`, which SplitPro's recurring expenses and its cache cleanup are
#: jobs of, with a foreign key onto its job table. It installs into one
#: database, which has to be the application's.
_PG_CRON = 'pg_cron'

#: PostgreSQL's settings for `pg_cron`. A job runs in a background worker: run
#: the default way, `pg_cron` opens a connection to the server as the job's
#: owner, which CloudNativePG's `pg_hba` admits only with a password the job
#: does not have, so every run would fail as `connection failed`.
_PARAMETERS: Mapping[str, str] = {'cron.database_name': DBNAME, 'cron.use_background_workers': 'on'}

#: What a database initialized empty runs as the superuser in the
#: application's database, before the server first migrates it: `pg_cron`
#: created, which SplitPro's migration otherwise creates as the owner, and
#: `pg_cron` refuses to anyone else; and the owner allowed the foreign key its
#: schema puts on the jobs, and to read and clear their runs.
APPLICATION_SQL: Sequence[str] = (
    f'CREATE EXTENSION IF NOT EXISTS {_PG_CRON};',
    f'GRANT USAGE ON SCHEMA cron TO {DBNAME};',
    f'GRANT SELECT, INSERT, UPDATE, DELETE, REFERENCES ON cron.job TO {DBNAME};',
    f'GRANT SELECT, DELETE ON cron.job_run_details TO {DBNAME};',
)

#: Where the image's working directory is, which the server resolves its
#: receipts and Next.js its cache under, and where Node.js stages uploads.
_WORKDIR = '/app'
_UPLOADS = f'{_WORKDIR}/uploads'
_NEXT_CACHE = f'{_WORKDIR}/.next/cache'
_TMP = '/tmp'

#: Where the legacy readings the bases below cite were taken.
_LEGACY_OVER = 'the 30 days to 2026-12-05 11:03Z'
_LEGACY_IN = "the legacy cluster's Prometheus, `prometheus-prometheus-prometheus-0`"

#: What the database's instance asks for and is held to, in the instance,
#: the drill's recovered one and the recovery at the land alike. Its working
#: set is PostgreSQL's default 128 MB of `shared_buffers`, shared memory the
#: kernel does not reclaim, and about 60 MiB of backends above it, so the
#: request is the working set rather than the resident memory. Its CPU is a
#: few millicores; the limit is for the replay of WAL, in the recovery from
#: the legacy store at the land and in a crash recovery.
_DATABASE_RESOURCES = Resources(
    Memory(request=192, limit=384),
    Cpu(request=10, limit=500),
    Legacy(
        declared='`splitpro/postgres`: requests cpu 100m, memory 256Mi; limits memory 512Mi; no CPU limit',
        working_set=188.0,
        cpu=0.1014,
        throttled=None,
        kills=0,
        node=LegacyNode.HOMELAB,
        window=_LEGACY_OVER,
        source=_LEGACY_IN,
    ),
)


def _from_secret(variable: str, secret: pulumi.Input[str], key: str) -> k8s.core.v1.EnvVarArgs:
    return k8s.core.v1.EnvVarArgs(
        name=variable,
        value_from=k8s.core.v1.EnvVarSourceArgs(secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=secret, key=key)),
    )


#: The receipts' claim's base name, and its size in GiB: a receipt is
#: resized to a WebP of at most 1200 pixels across, a few hundred kB with
#: its thumbnail.
_RECEIPTS = 'uploads'
_RECEIPTS_GIB = 2

#: Each empty directory the server writes to: its volume's name, where it is
#: mounted, and its size limit.
_EMPTY_DIRECTORIES: Sequence[tuple[str, str, str]] = (
    ('cache', _NEXT_CACHE, '256Mi'),
    # One upload at a time, each under `UPLOAD_MAX_FILE_SIZE_MB`, 10 MB by
    # default.
    ('tmp', _TMP, '64Mi'),
)


def _probe(*, period_seconds: int, failure_threshold: int | None = None) -> k8s.core.v1.ProbeArgs:
    """A probe of the server's root.

    A start runs the jobs the server schedules beside its answers, and an
    answer waits on them; the timeout clears that wait with room.
    """
    return k8s.core.v1.ProbeArgs(
        http_get=k8s.core.v1.HTTPGetActionArgs(path='/', port='http'),
        timeout_seconds=30,
        period_seconds=period_seconds,
        failure_threshold=failure_threshold,
    )


def _server(
    image: ImagePin,
    client: conventions.sso.Client,
    *,
    issuer: conventions.sso.Issuer,
    auth_secret: pulumi.Input[str],
    database_secret: str,
    receipts: Claim,
) -> k8s.core.v1.PodSpecArgs:
    """The server's pod: SplitPro, reading the ported Secret and the database owner's, on its receipts and empty directories, reaching the issuer at its alias."""
    plain = {
        # The runtime sets `HOSTNAME` to the pod's name, which Next.js binds
        # otherwise, and a port-forward reaches the pod on its loopback.
        'HOSTNAME': '0.0.0.0',
        'PORT': str(PORT),
        'NEXTAUTH_URL': client.served,
        'OIDC_NAME': OIDC_NAME,
        'OIDC_WELL_KNOWN_URL': f'{issuer.url.rstrip("/")}/.well-known/openid-configuration',
        # Read as `!!value`, so any value turns it on and only its absence
        # turns it off.
        'OIDC_ALLOW_DANGEROUS_EMAIL_LINKING': 'true',
        # No `EMAIL_SERVER_HOST`, so NextAuth registers no sign-in by mail
        # link and invitations have no mail to send; this refuses the
        # accounts such a sign-in would make, should one ever be configured.
        # `INVITE_ONLY` stays unset: SplitPro refuses every new account under
        # it, the first one included.
        'DISABLE_EMAIL_SIGNUP': 'true',
        'ENABLE_SENDING_INVITES': 'false',
        # The default, `/home`, is the project's landing page.
        'DEFAULT_HOMEPAGE': '/balances',
        # The rates provider that needs no key.
        'CURRENCY_RATE_PROVIDER': 'frankfurter',
        # The `pg_cron` job that clears cached rates and bank data.
        'CLEAR_CACHE_CRON_RULE': '0 2 * * 0',
        'CACHE_RETENTION_INTERVAL': '2 days',
    }
    container = k8s.core.v1.ContainerArgs(
        name=NAME,
        image=str(image),
        ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
        env=[
            *(k8s.core.v1.EnvVarArgs(name=key, value=value) for key, value in plain.items()),
            # CloudNativePG's Secret for the owner carries a ready connection
            # string, its password escaped.
            _from_secret('DATABASE_URL', database_secret, 'uri'),
            _from_secret('NEXTAUTH_SECRET', auth_secret, _SESSION_SECRET),
            _from_secret('OIDC_CLIENT_ID', auth_secret, _CLIENT_ID),
            _from_secret('OIDC_CLIENT_SECRET', auth_secret, _CLIENT_SECRET),
        ],
        # The schema's migrations run in the server at every start, so a
        # first start after an upgrade can take minutes before it answers.
        startup_probe=_probe(period_seconds=5, failure_threshold=60),
        readiness_probe=_probe(period_seconds=10),
        # It runs at its resident memory, and its working set rises above
        # that while a receipt is resized. Its CPU is a few millicores at
        # rest, and resizing is its burst: a 12-megapixel receipt takes over
        # a minute at a tenth of a core, past the 15 s Envoy gives a route
        # that sets no timeout, and under ten seconds at one core, which
        # also brings a start's work down to a few seconds.
        resources=Resources(
            Memory(request=192, limit=640),
            Cpu(request=10, limit=1000),
            Legacy(
                declared='`splitpro/splitpro`: requests cpu 50m, memory 384Mi; limits memory 768Mi; no CPU limit',
                working_set=269.9,
                cpu=0.0328,
                throttled=None,
                kills=0,
                node=LegacyNode.HOMELAB,
                window=_LEGACY_OVER,
                source=_LEGACY_IN,
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='receipts', mount_path=_UPLOADS),
            *(k8s.core.v1.VolumeMountArgs(name=volume, mount_path=path) for volume, path, _ in _EMPTY_DIRECTORIES),
        ],
    )
    return k8s.core.v1.PodSpecArgs(
        # It speaks HTTP, PostgreSQL and OpenID Connect, and never Kubernetes.
        automount_service_account_token=False,
        # SplitPro validates its environment at its start; a variable per
        # Service in the namespace is nothing it reads.
        enable_service_links=False,
        # The claim binds where its first consumer is placed, so the pod
        # states the constraints the claim and its movers were given.
        **receipts.constraints.pod_fields(),
        host_aliases=issuer_aliases(issuer),
        security_context=restricted_pod(SPLITPRO_USER),
        containers=[container],
        volumes=[
            k8s.core.v1.VolumeArgs(
                name='receipts',
                persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(claim_name=receipts.name),
            ),
            *(
                k8s.core.v1.VolumeArgs(name=volume, empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit=limit))
                for volume, _, limit in _EMPTY_DIRECTORIES
            ),
        ],
    )


# -- the recovery layer ----------------------------------------------------------
#
# The land recovers the database once from the legacy store, where the legacy
# cluster archived under its `Cluster`'s name, with the legacy Secret's
# service-account key ported as it is (rfc-008 §4.3). After the recovery the
# database archives to the backup bucket, and nothing reads the legacy store.
#
# The layer is everything in this module and in `tests/test_apps_splitpro.py`
# that names the recovery. Today that is `RECOVERY_KEY` with its entry in
# `__all__`, the import of `Recovery`, `_RECOVERY_DATA_KEY`, `_LEGACY_STORE`,
# `_LEGACY_SERVER` and
# `_recovery` here, the module docstring's last paragraph, and the
# `recovery_key` parameter of `SplitPro` with its sentence in the class's
# docstring and the `recovery` it hands `database`; and there
# the import of `RECOVERY_KEY`, `OBJECT_STORE`, `RECOVERY_CIPHERTEXT`, the
# `recovery_key` its `declare` hands and the cases under "the recovery layer". It goes with Wave A2's
# cut, slice 32 (rfc-008 §10.3), once the database has archived a base backup
# of its own. The `Cluster`'s `bootstrap` and `externalClusters` change with
# it, which that slice's preview shows.

#: The legacy Secret holding the service account's key that reads the legacy
#: store, ported as it is.
RECOVERY_KEY = PortedSecret(name='splitpro-db', namespace=NAMESPACE, keys=('gcs_credentials',))
(_RECOVERY_DATA_KEY,) = RECOVERY_KEY.keys

#: The store the legacy database archives to, and the legacy `Cluster`'s
#: name, which Pulumi suffixed and which the legacy archive is kept under as
#: its server name.
_LEGACY_STORE = 'gs://splitpro-postgresql-backup'
_LEGACY_SERVER = 'splitpro-db-61dcba6a'


def _recovery(recovery_key: Ciphertext) -> Recovery:
    """The legacy store the database recovers from once, read with the ported key."""
    return Recovery(
        destination_path=_LEGACY_STORE,
        server_name=_LEGACY_SERVER,
        key=_RECOVERY_DATA_KEY,
        ciphertext=recovery_key.of(RECOVERY_KEY)[_RECOVERY_DATA_KEY],
    )


# -- the component ---------------------------------------------------------------


class SplitPro(Component, pulumi_type='kluster:apps:SplitPro'):
    """SplitPro's namespace, its ported Secret, its database, its Deployment and Service, and what its exposure derives.

    `exposure` is its row of the route census and `client` its row of the
    single sign-on census; `issuer` is the portal's issuer, whose URL the
    server discovers the portal's endpoints from and whose name its pod reaches
    at the issuer's addresses (`issuer_aliases`). `image` is the pin the server
    runs, `database_image` the `pg_cron` operand its database runs and
    `drill_image` the restore drill's. `auth` is the ciphertext
    `kluster.lib.k8s.sealed_ciphertext` reads for the ported Secret, `AUTH`;
    `recovery_key` the one it reads for `RECOVERY_KEY`, which the recovery
    layer reads (above). `database_writer_key` and `receipts_writer_key` are
    the ciphertexts of the namespace's sealed writer keys of the barman family,
    which the database's archive is written with, and of the VolSync family,
    which the receipts' backups are; `spot_restore` is the images those
    backups' weekly drill runs. `fronts` is what the program read for `expose`.
    The providers arrive in `opts`: the Kubernetes provider for the cluster's
    objects and the Cloudflare one for its record.
    """

    namespace: ApplicationNamespace
    auth: crds.bitnami.v1alpha1.SealedSecret
    receipts: Claim
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        client: conventions.sso.Client,
        issuer: conventions.sso.Issuer,
        image: ImagePin,
        database_image: ImagePin,
        drill_image: ImagePin,
        auth: Ciphertext,
        recovery_key: Ciphertext,
        database_writer_key: Ciphertext,
        receipts_writer_key: Ciphertext,
        spot_restore: SpotRestoreImages,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        refuse_sign_in(client, _SIGN_IN)
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(
            f'{name}-namespace', name=NAMESPACE, api_clients=API_CLIENTS, opts=self.child_opts()
        )
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it.
        namespace = self.namespace.namespace.metadata.name
        # A value or a database names its namespace as a string, so its
        # objects wait for it here.
        behind = self.child_opts(depends_on=[self.namespace.namespace])

        self.auth = sealed_value(f'{name}-auth', AUTH, ciphertext=auth, opts=behind)
        database(
            f'{name}-database',
            DATABASE,
            _DATABASE_GIB,
            conventions.PRECIOUS,
            namespace=NAMESPACE,
            image=database_image,
            dbname=DBNAME,
            resources=_DATABASE_RESOURCES,
            constraints=self.constraints,
            writer_key=database_writer_key,
            drill=Drill(table=_DRILL_TABLE, extensions=(_PG_CRON,)),
            drill_image=drill_image,
            land_generation=_LAND_GENERATION,
            recovery=_recovery(recovery_key),
            shared_preload_libraries=(_PG_CRON,),
            parameters=_PARAMETERS,
            post_init_application_sql=APPLICATION_SQL,
            opts=behind,
        )
        # What a receipt annotates is an expense, which the database keeps as
        # `PRECIOUS`, and a receipt is a photo of a paper nobody keeps: lost,
        # it is not taken again, so it is kept as long as the expense's row.
        self.receipts = claim(
            f'{name}-receipts',
            _RECEIPTS,
            _RECEIPTS_GIB,
            backed(conventions.PRECIOUS, receipts_writer_key, databases=(), images=spot_restore),
            namespace=NAMESPACE,
            uid=SPLITPRO_USER,
            constraints=self.constraints,
            land_generation=_LAND_GENERATION,
            protect=True,
            opts=behind,
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pod when a Secret it reads changes; the
                # server reads them only at its start.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # The server migrates the schema at its start: a second pod
                # beside the old one would migrate under it.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(
                        labels=dict(LABELS), annotations=dict(self.receipts.pod_annotations)
                    ),
                    spec=_server(
                        image,
                        client,
                        issuer=issuer,
                        auth_secret=self.auth.metadata.name,
                        # CloudNativePG names the owner's Secret after the
                        # cluster: `<cluster>-app`.
                        database_secret=f'{DATABASE}-app',
                        receipts=self.receipts,
                    ),
                ),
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
