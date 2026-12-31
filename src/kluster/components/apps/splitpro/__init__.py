"""SplitPro, the expense splitter, signing its users in through the portal (rfc-008 §5.3).

One server, and beside it its database, one CNPG instance
(`kluster.components.apps.database`), which archives to the databases' bucket.
Receipts, and the pictures of users and groups, are kept on a claim of their
own, `PRECIOUS` and protected. It declares nothing that holds it to a site,
so the scheduler places the server on any node
(`kluster.lib.k8s.UNCONSTRAINED`) and the instance on any of its
architecture; each is kept to its claim's node once bound, and writes in the
claim's blockio class. **The database starts from its own archive**
(`OwnArchive`) whenever its `Cluster` is made.

**The portal is the only sign-in.** The server signs in through the client the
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

**A member's key to the REST API is a way in beside the portal.** Each member
makes and revokes their own, once signed in. Whoever holds one, from anywhere
on the internet, reads what that member reads of expenses, balances and
groups, and of friends with their names and mail addresses; adds expenses, and
changes any that the member takes part in; and uploads receipts. It deletes
nothing, makes no other key and does not reach the account (`docs/API.md`
upstream, at v2.2.1). The keys are on, since a member's own tool has no other
way to enter an expense, and it gets less than the member's session
(threat-model.md §4). A key made with no expiry lasts, so taking a person out
of the client's policy ends neither their keys nor their session: operations.md
§10.3 ends both.

**A recurring expense comes due by its day, in the household's time zone**
(`_TIME_ZONE`). Each is a job of `pg_cron`, at midnight, which is the server's
`RECURRENCE_TIME` where nothing sets it. Whose midnight that is, and whose
first or last day of a month, is the database's `cron.timezone`, which the
server reads there, so it is a setting of the database alone (`_PARAMETERS`).

**The server's role owns its database and is no superuser.** PostgreSQL shows
`cron.timezone` to a superuser and to members of `pg_read_all_settings` alone,
so the role is one (`_MEMBERSHIPS`). Every run of a recurring expense reads the
zone, and without the membership none makes its expense, which only
`cron.job_run_details` says. What the role needs of `pg_cron`'s own objects no
field of the operator grants: the jobs and their runs, and `cron.alter_job`,
which a change of a schedule calls. A superuser granted those, and operations.md
§3.8 says which restore leaves them out.

**The server starts after its database** (`kluster.components.apps.startup`).
By its source, at v2.2.1, it tries the database for a minute, migrates it, and
exits where either fails (`src/instrumentation.ts`, `src/migrations/retry.ts`).
A recovery keeps the database away for longer than that minute. Where a step
after the migrations fails, or its environment is refused, the server stays up
and answers every request with an error until its startup probe ends it.

The image names no user, so the pod states a numeric one, as `restricted`
requires (rfc-008 §10.2): the image's own `node`. Its root filesystem is
read-only, and the server writes to its receipts' claim and to two empty
directories: Next.js's image cache, and `/tmp`, where each upload is staged
before it is resized into the receipts. It sends no mail.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Backend, declared_constraints, expose, issuer_aliases, storage
from kluster.components.apps.database import API_CLIENTS, Database, Drill, OwnArchive, database
from kluster.components.apps.pod import pod
from kluster.components.apps.sign_in import SignIn, refuse_sign_in
from kluster.components.apps.startup import starts_after
from kluster.components.cilium import InternetPoolMembers
from kluster.conventions.routes import Exposure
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
    restricted_container,
    sealed_value,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'AUTH',
    'DATABASE',
    'DBNAME',
    'LABELS',
    'NAME',
    'NAMESPACE',
    'OIDC_NAME',
    'PORT',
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

#: The claim's size in GiB. It holds 0.6 GiB, read on 2026-12-19: 31 MB of
#: databases, 9 MB of them the application's, and 560 MB of WAL, of which the
#: operator keeps 512 MB (`wal_keep_size`) whatever the archive has taken. The
#: room is 1.4 GiB: the WAL between two checkpoints may reach 1 GiB
#: (`max_wal_size`), and with the archive out of reach the room takes two
#: weeks of unarchived WAL at that day's 96 MB a day. The application's own
#: growth is tens of megabytes.
_DATABASE_GIB = 2

#: The table the restore drill counts, which SplitPro's first migration
#: creates and every database in use holds rows in.
_DRILL_TABLE = 'Expense'

#: `pg_cron`, which SplitPro's recurring expenses and its cache cleanup are
#: jobs of, with a foreign key onto its job table. It installs into one
#: database, which has to be the application's.
_PG_CRON = 'pg_cron'

#: The household's time zone, whose calendar a recurring expense goes by. No
#: change of its clocks falls on midnight, so each day has one.
_TIME_ZONE = 'America/Los_Angeles'

#: PostgreSQL's settings for `pg_cron`. A job runs in a background worker: run
#: the default way, `pg_cron` opens a connection to the server as the job's
#: owner, which CloudNativePG's `pg_hba` admits only with a password the job
#: does not have, so every run would fail as `connection failed`. PostgreSQL
#: reads each of them only as it starts, so the operator restarts the instance
#: to change one.
_PARAMETERS: Mapping[str, str] = {
    'cron.database_name': DBNAME,
    'cron.timezone': _TIME_ZONE,
    'cron.use_background_workers': 'on',
}

#: What the owner is a member of: the role that PostgreSQL shows every setting
#: to, `cron.timezone` among them.
_MEMBERSHIPS = ('pg_read_all_settings',)

#: Where the image's working directory is, which the server resolves its
#: receipts and Next.js its cache under, and where Node.js stages uploads.
_WORKDIR = '/app'
_UPLOADS = f'{_WORKDIR}/uploads'
_NEXT_CACHE = f'{_WORKDIR}/.next/cache'
_TMP = '/tmp'

#: Where and over what the readings the bases below state were taken.
_READ_IN = "this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`"
_READ_OVER = '2026-12-06 08:17Z to 2026-12-09 08:17Z'

#: What the database's instance asks for and is held to, in the instance and
#: the drill's recovered one alike. PostgreSQL's default 128 MB of
#: `shared_buffers` is shared memory the kernel does not reclaim, charged to
#: the container as the database's pages are read into it, so the working set
#: grows with the database, and the request is the working set's peak over
#: the soak rather than the resident memory. Its CPU is a few millicores; the
#: limit is for the replay of WAL, in the drill's recovery and in a crash
#: recovery.
_DATABASE_RESOURCES = Resources(
    Memory(request=72, limit=384),
    Cpu(request=10, limit=500),
    Measured(
        working_set=71.2,
        memory_limit=384,
        cpu=0.0113,
        cpu_limit=500,
        throttled=0.02,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window=_READ_OVER,
        source=_READ_IN,
        start=Start.bounded(
            binary=65.1,
            heap=25.7,
            cpu_limit=500,
            seconds=7,
            nodes=(NodeClass.WORKER,),
            window=3590,
            source=(
                "its instance's start on the worker at 2026-12-10 13:36Z; its binary postgres and the libraries it "
                'links'
            ),
        ),
        note=(
            "its architecture keeps the instance, and the drill's recovered one, to the worker, where it was read. "
            'No reading covers a recovery, whose replay of WAL the CPU limit is for'
        ),
    ),
)


def _from_secret(variable: str, secret: pulumi.Input[str], key: str) -> k8s.core.v1.EnvVarArgs:
    return k8s.core.v1.EnvVarArgs(
        name=variable,
        value_from=k8s.core.v1.EnvVarSourceArgs(secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=secret, key=key)),
    )


#: The uploads' claim's base name, and its size in GiB, which its node's pool
#: reserves whole: the least a claim takes. The server keeps each image a
#: person uploads, a receipt or a user's or a group's picture, as a WebP of at
#: most 1200 pixels across with its thumbnail, a few hundred kB together for a
#: photo, and stages the upload elsewhere (`_EMPTY_DIRECTORIES`). So the claim
#: has room for thousands of them.
_RECEIPTS = 'uploads'
_RECEIPTS_GIB = 1

#: Each empty directory the server writes to: its volume's name, where it is
#: mounted, and its size limit.
_EMPTY_DIRECTORIES: Sequence[tuple[str, str, str]] = (
    ('cache', _NEXT_CACHE, '256Mi'),
    # One upload at a time, each under `UPLOAD_MAX_FILE_SIZE_MB`, 10 MB by
    # default.
    ('tmp', _TMP, '64Mi'),
)


def _probe(path: str, *, period_seconds: int, failure_threshold: int | None = None) -> k8s.core.v1.ProbeArgs:
    """A probe of what the server says of itself at `path`.

    It says so once the start's migrations are done, and answers with an error
    where the start failed. A start runs the jobs the server schedules beside its
    answers, and an answer waits on them; the timeout clears that wait with
    room.
    """
    return k8s.core.v1.ProbeArgs(
        http_get=k8s.core.v1.HTTPGetActionArgs(path=path, port='http'),
        timeout_seconds=30,
        period_seconds=period_seconds,
        failure_threshold=failure_threshold,
    )


def _server(
    constraints: Constraints,
    image: ImagePin,
    client: conventions.sso.Client,
    *,
    issuer: conventions.sso.Issuer,
    auth_secret: pulumi.Input[str],
    database: Database,
    receipts: storage.Claim,
) -> k8s.core.v1.PodTemplateSpecArgs:
    """The server's pod: SplitPro, started after its database, reading the ported Secret and the database owner's, on its receipts and empty directories, reaching the issuer at its alias."""
    plain = {
        # The runtime sets `HOSTNAME` to the pod's name, which Next.js binds
        # otherwise, and a port-forward reaches the pod on its loopback.
        'HOSTNAME': '0.0.0.0',
        'PORT': str(PORT),
        'NEXTAUTH_URL': client.served,
        'OIDC_NAME': OIDC_NAME,
        'OIDC_WELL_KNOWN_URL': f'{issuer.url.rstrip("/")}/.well-known/openid-configuration',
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
        # The `pg_cron` job that clears cached rates and bank data, in the
        # time zone of every job.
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
            _from_secret('DATABASE_URL', database.owner_secret, 'uri'),
            _from_secret('NEXTAUTH_SECRET', auth_secret, _SESSION_SECRET),
            _from_secret('OIDC_CLIENT_ID', auth_secret, _CLIENT_ID),
            _from_secret('OIDC_CLIENT_SECRET', auth_secret, _CLIENT_SECRET),
        ],
        # The schema's migrations run in the server at every start, so a
        # first start after an upgrade can take minutes before it answers.
        startup_probe=_probe('/api/healthz', period_seconds=5, failure_threshold=60),
        # It asks the database, which every page needs, and `/api/healthz`
        # does not.
        readiness_probe=_probe('/api/readyz', period_seconds=10),
        # It runs at its resident memory, and its working set rises above
        # that while a receipt is resized. Its CPU is a few millicores at
        # rest, and resizing is its burst: a 12-megapixel receipt takes over
        # a minute at a tenth of a core, past the 15 s Envoy gives a route
        # that sets no timeout, and under ten seconds at one core, which
        # also brings a start's work down to a few seconds.
        resources=Resources(
            Memory(request=192, limit=640),
            Cpu(request=10, limit=1000),
            Measured(
                working_set=190.0,
                memory_limit=640,
                cpu=0.0160,
                cpu_limit=1000,
                throttled=0.44,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window=_READ_OVER,
                source=_READ_IN,
                start=Start.bounded(
                    binary=135.0,
                    heap=176.5,
                    cpu_limit=1000,
                    seconds=5,
                    nodes=(NodeClass.WORKER,),
                    window=295,
                    source=(
                        "the start on the worker at 2026-12-07 01:45Z; its binary node and its query engine's library"
                    ),
                ),
                note=(
                    'it was read on the worker, where its claim held it. A claim made afresh binds where the pod '
                    'is next placed, which may be a control plane, where no reading covers its CPU and its 1000m '
                    'limit is half the two cores'
                ),
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='receipts', mount_path=_UPLOADS),
            *(k8s.core.v1.VolumeMountArgs(name=volume, mount_path=path) for volume, path, _ in _EMPTY_DIRECTORIES),
        ],
    )
    return pod(
        constraints,
        labels=LABELS,
        # SplitPro validates its environment at its start; a variable per
        # Service in the namespace is nothing it reads.
        enable_service_links=False,
        host_aliases=issuer_aliases(issuer),
        init_containers=starts_after(database),
        containers=[container],
        volumes={
            'receipts': receipts,
            **{
                volume: k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit=limit)
                for volume, _, limit in _EMPTY_DIRECTORIES
            },
        },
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
    `kluster.lib.k8s.sealed_ciphertext` reads for the ported Secret, `AUTH`.
    `database_writer_key` and `receipts_writer_key` are
    the ciphertexts of the namespace's sealed writer keys of the barman family,
    which the database's archive is written with, and of the VolSync family,
    which the receipts' backups are. `fronts` is what the program read for
    `expose`. The providers arrive in `opts`: the Kubernetes provider for the
    cluster's objects and the Cloudflare one for its record.
    """

    namespace: ApplicationNamespace
    auth: crds.bitnami.v1alpha1.SealedSecret
    database: Database
    receipts: storage.Claim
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
        database_writer_key: Ciphertext,
        receipts_writer_key: Ciphertext,
        fronts: InternetPoolMembers,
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
        self.database = database(
            f'{name}-database',
            DATABASE,
            _DATABASE_GIB,
            conventions.PRECIOUS,
            namespace=NAMESPACE,
            image=database_image,
            dbname=DBNAME,
            origin=OwnArchive(),
            # The worker's, where the data directory was first written.
            architecture='amd64',
            resources=_DATABASE_RESOURCES,
            constraints=self.constraints,
            writer_key=database_writer_key,
            drill=Drill(table=_DRILL_TABLE, extensions=(_PG_CRON,)),
            drill_image=drill_image,
            shared_preload_libraries=(_PG_CRON,),
            parameters=_PARAMETERS,
            owner_memberships=_MEMBERSHIPS,
            opts=behind,
        )
        # What a receipt annotates is an expense, which the database keeps as
        # `PRECIOUS`, and a receipt is a photo of a paper nobody keeps: lost,
        # it is not taken again, so it is kept as long as the expense's row.
        self.receipts = storage.claim(
            f'{name}-receipts',
            _RECEIPTS,
            _RECEIPTS_GIB,
            storage.backed(
                conventions.PRECIOUS,
                receipts_writer_key,
                may_be_empty='it holds what people upload, and it is empty until someone uploads something',
            ),
            namespace=NAMESPACE,
            uid=SPLITPRO_USER,
            generation=1,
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
                template=_server(
                    self.constraints,
                    image,
                    client,
                    issuer=issuer,
                    auth_secret=self.auth.metadata.name,
                    database=self.database,
                    receipts=self.receipts,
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
