"""immich, the photo library (rfc-008 §5.6).

Four workloads in one namespace, `NAMESPACE`, which is the legacy one because
the ported ciphertexts are sealed to it (declarative/workloads.md §5):

-   **the server**, which serves the web interface, the mobile apps and the
    API, and runs the jobs that derive thumbnails, transcodes and metadata;
-   **its machine-learning service**, which the server asks for search
    embeddings, faces and text in images, at `ML_SERVICE`;
-   **its queue store**, a Valkey of its own (Redis-compatible), which BullMQ
    keeps the jobs in, holding nothing a restart should keep: a lost queue
    re-runs. Its metrics exporter runs beside it, on `REDIS_METRICS`;
-   **its database**, the application base's shape
    (`kluster.components.apps.database`), on CloudNativePG's
    `standard-bookworm` operand with VectorChord mounted as an
    `ImageVolume` extension.

**The server runs at the home site, and the machine-learning service beside the
GPU.** The library is on the NAS, which the home site alone reaches, so the
claim on it holds the server's pod there (`storage.NasClaim.constraints`). Both the
server and the machine-learning service use the GPU, through the namespace's
one request of it (`kluster.components.gpu.gpu_request`), the server for
ffmpeg's QSV transcodes and the service for OpenVINO, which keeps each to the
node offering it (`kluster.components.apps.GPU_HOLD`), where the server's and
service's cache claims bind with them. The component declares nothing else that
holds it to a site (`kluster.lib.k8s.UNCONSTRAINED`), so the scheduler places
its queue store on any node, and the database on any of its architecture. The
server's rollout is `Recreate`, since it migrates the database as it starts,
which a predecessor still serving would run against (`_STOP_FIRST`). The
service's and queue store's rollouts start the successor beside its
predecessor, the Deployment's default: the GPU is shared among the containers
that request it (`kluster.components.gpu.gpu_values`), so the service's
successor starts while its predecessor still holds it.

**What it keeps, and where** (rfc-008 §4.2):

-   the library, originals, thumbnails and encoded video together under one
    media root, `LIBRARY` on the export, writable, mounted at `MEDIA`, where the
    legacy pod mounted it: every path the database records is under it. The
    server keeps the root it last ran with, and started under another it
    rewrites every recorded path to it;
-   the directories of it in `COPIED`, backed up daily to the archive bucket,
    which this component declares (`kluster.components.backup.archive`);
-   the server's cache, mounted at `CACHE`, in an unbacked `local` claim
    (`storage.off`);
-   the models, 11 GiB that the service downloads again, in a claim nothing
    backs up (`storage.off`), so the namespace has no restic repository;
-   the database, archived by barman under `PRECIOUS`, which is the
    namespace's one backup family (`conventions.backup.BACKED_NAMESPACES`).

**The database mounts VectorChord as an `ImageVolume` extension and reconciles
its extensions declaratively.** Creating `vchord`, pgvector's `vector` it
depends on, and `earthdistance` takes a superuser, and the server connects as
the database's owner; a protected CloudNativePG `Database` resource reconciles
every extension the server expects (with `vector` ahead of `vchord` and `cube`
ahead of `earthdistance`), pinning `vchord` to the version read from
`vchord_image`'s tag so the mounted extension image and the declared extension
cannot drift. The instance preloads `vchord` alone and archives under
`DATABASE_SERVER`. Its restore drill checks the assets' table and the two
vector extensions immich searches with, `vchord` and `vector`. The server
reaches the database as its owner, by the `Database` the call returns.

**The server starts after its database and its queue store**
(`kluster.components.apps.startup`). By its source, at the pinned v4.0.1, it
exits at its start without either: its first query is awaited by nothing that
catches its failure (`server/src/main.ts`), and neither are the subscriptions
of its websocket adapter (`server/src/middleware/websocket.adapter.ts`). Its
machine-learning service is no need of its start: it polls that service's
health and logs a change.

**Configuration is locked per field**: immich resolves each setting across
`Default` → `Database` → `File` → `Env` (`server/dist/utils/config.js`,
`server/dist/services/system-config.service.js`, at the pinned v4.0.1), so
fields declared in `IMMICH_CONFIG_FILE` or `IMMICH_CONFIG_*` environment
variables are locked read-only in the admin interface, while settings the
component leaves at their defaults remain editable in the admin interface and
persisted in the database. Non-secret declared settings live in an immutable
`ConfigMap` mounted read-only at `_CONFIG_DIRECTORY`, which the server reads
at `CONFIG_FILE` (`IMMICH_CONFIG_FILE`). `IMMICH_CONFIG_*` environment
variables override the file per field, so the OAuth client secret stays in the
ported `SealedSecret` (`CONFIG`, exposed through `CONFIG_SECRET` as
`IMMICH_CONFIG_OAUTH_CLIENT_SECRET`), and the machine-learning service URL is
passed as `IMMICH_CONFIG_MACHINE_LEARNING_URLS`. What the file says beyond
immich's defaults:

-   the server's external address, its client's (`Client.served`);
-   mail through the cluster's relay, `exim.HOST` on `exim.PORT`, in the
    clear, since the relay serves no certificate, from a send-as alias of the
    relay's account, which Gmail keeps as From; the server's pods carry
    `conventions.MAIL_SENDER_LABEL`, which is how the relay admits them;
-   sign-in through the portal alone, as the census's client (`client`), with
    password login and local passkeys off: every account is linked to a portal
    identity. The issuer is the portal's, and the scopes and the token
    endpoint's authentication are the client's. A browser comes back to the
    client's host, and the mobile app to `MOBILE_REDIRECT`, so a client that
    does not register each of them is refused
    (`kluster.components.apps.sign_in`);
-   the trash, on, which keeps a deleted photo for `_TRASH_DAYS`;
-   the job concurrency, the transcoding and the storage template the
    legacy file states, each with its reason beside it in
    `server_configuration`.

**It is reached at one name**, its client's host, which its route row serves
with no gate: immich signs its users in itself, and its mobile app sends no
portal session. That holds of every client's host (`conventions.sso`). The row
is `Direct` on `internet`, since the proxy refuses an upload over its body
limit and immich sends an asset whole (rfc-008 §4.1); that is the row's to say.

The images are `immich-server`, `immich-machine-learning` in its OpenVINO
flavour, the official `valkey` with `redis_exporter` beside it, upstream
CloudNativePG's `standard-bookworm` operand, and the `vchord` `ImageVolume`
extension image. The server, machine-learning, and queue-store images state no
numeric user, so each pod states one, as the namespace's `restricted` level
requires (rfc-008 §10.2): the server and the service run as `USER`, which
writes the NAS as the export's anonymous user whatever it is, and the queue
store's pod as the image's `valkey`, by number.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import (
    Backend,
    declared_constraints,
    exim,
    expose,
    issuer_aliases,
    storage,
)
from kluster.components.apps.database import Database, Drill, ExtensionImage, ManagedExtension, OwnArchive, database
from kluster.components.apps.pod import pod
from kluster.components.apps.sign_in import SignIn, refuse_sign_in
from kluster.components.apps.startup import Store, starts_after
from kluster.components.backup.archive import ArchiveBucket
from kluster.components.cilium import InternetPoolMembers
from kluster.components.gpu import GpuRequest, gpu_request
from kluster.conventions.routes import Exposure
from kluster.conventions.sso import Client, Issuer
from kluster.lib.k8s import (
    ApiClients,
    ApplicationNamespace,
    Ciphertext,
    Constraints,
    Cpu,
    Legacy,
    LegacyNode,
    Memory,
    PortedSecret,
    Resources,
    application_namespace,
    immutable_config_map,
    restricted_container,
    restricted_pod,
    sealed_value,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'CACHE',
    'CLIENT_ID',
    'CONFIG',
    'CONFIG_FILE',
    'CONFIG_SECRET',
    'DATABASE',
    'DATABASE_SERVER',
    'DBNAME',
    'LIBRARY',
    'MEDIA',
    'ML_LABELS',
    'ML_PORT',
    'ML_SERVICE',
    'MOBILE_REDIRECT',
    'NAMESPACE',
    'REDIS',
    'REDIS_LABELS',
    'REDIS_METRICS',
    'REDIS_PORT',
    'REDIS_SECRET',
    'REDIS_SERVICE',
    'REDIS_USER',
    'SERVER_LABELS',
    'SERVER_PORT',
    'SERVER_SERVICE',
    'USER',
    'WEB_REDIRECT_PATHS',
    'Immich',
    'server_configuration',
)

#: The legacy namespace, which the ported ciphertexts are sealed to and whose
#: barman writer key `conventions.backup.BACKED_NAMESPACES` names.
NAMESPACE = 'immich'

#: The server's Deployment and Service, its labels, and the port it serves on,
#: which the Service forwards on unchanged.
SERVER_SERVICE = 'immich-server'
SERVER_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': SERVER_SERVICE}
SERVER_PORT = 2283

#: The machine-learning service's Deployment and Service, its labels, and the
#: port it serves on.
ML_SERVICE = 'immich-machine-learning'
ML_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': ML_SERVICE}
ML_PORT = 3003

#: The queues' Valkey (Redis-compatible): its Deployment and Service, its
#: labels, its port, and its user and group, the official image's `valkey`, by
#: number.
REDIS_SERVICE = 'immich-redis'
REDIS_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': REDIS_SERVICE}
REDIS_PORT = 6379
REDIS_USER = 999

#: The port the queue store's exporter serves its metrics on, its default, named
#: `metrics` on its container.
REDIS_METRICS = 9121

#: The user and group the server and the machine-learning service run as.
#: Neither image names one; any user that is not root serves, since the NAS
#: takes every write as its anonymous user.
USER = 1000

#: The path under the export that holds the library, where its files already
#: are, and where it is mounted: the media root the server is told and the
#: legacy pod mounted it at.
LIBRARY = 'Immich'
MEDIA = '/data'

#: The directories of the library that are backed up off site: the originals
#: with the sidecars beside them, and where an upload lies until it is moved
#: there. No other is: immich makes `thumbs/` and `encoded-video/` again from the
#: originals, `backups/` holds its dumps of the database, whose archive is
#: barman's, and `profile/` the accounts' pictures. A repository is named after
#: each, in the bucket, so a directory of another name is a repository of its
#: own. The figure is its mover's cache, in GiB (`storage.nas_claim`): the
#: originals' trees are 22 MB, which every day of a year written anew make
#: 8 GB, and those of the 42 snapshots kept from before it 1 GB more.
COPIED: Mapping[str, int] = MappingProxyType({'library': 10, 'upload': 1})

#: How long immich keeps what is deleted in it before the files go, in days,
#: its default.
_TRASH_DAYS = 30

#: Where the server and machine-learning service mount their unbacked local
#: cache claims (for the service, the image's `MACHINE_LEARNING_CACHE_FOLDER`,
#: under which it also points the caches of the libraries it loads).
CACHE = '/cache'

#: The ported Secret of the queue store's password, which the server, Valkey
#: and its exporter read.
REDIS = PortedSecret(name='immich', namespace=NAMESPACE, keys=('redis_pass',))
(_REDIS_KEY,) = REDIS.keys
REDIS_SECRET = k8s.core.v1.SecretKeySelectorArgs(name=REDIS.name, key=_REDIS_KEY)

#: The ported Secret of the OAuth client secret, read via
#: `IMMICH_CONFIG_OAUTH_CLIENT_SECRET`, and the non-secret configuration file's
#: path in its immutable ConfigMap.
CONFIG = PortedSecret(name='immich-config', namespace=NAMESPACE, keys=('oauth_client_secret',))
(_CLIENT_SECRET_KEY,) = CONFIG.keys
CONFIG_SECRET = k8s.core.v1.SecretKeySelectorArgs(name=CONFIG.name, key=_CLIENT_SECRET_KEY)
_CONFIG_KEY = 'immich-config.json'
_CONFIG_DIRECTORY = '/config'
CONFIG_FILE = f'{_CONFIG_DIRECTORY}/{_CONFIG_KEY}'

#: The `Cluster`'s name, which its Services and the operator's Secret of the
#: owner's credential are named after, and the application's database and its
#: owner, under the names the legacy cluster's carry.
DATABASE = 'immich-db'
#: The Barman archive's server name under the namespace's path, distinct from
#: `DATABASE` for the PostgreSQL 19 major line so WAL and base backups never
#: collide with an earlier major's timeline (declarative/workloads.md §4).
#: Remembered in the bucket: changing it moves the archive path and requires
#: a fresh base backup.
DATABASE_SERVER = 'immich-db-pg19'
DBNAME = 'app'

#: The client's identifier, as the legacy configuration states it in the
#: clear: a browser carries it in every authorization request, and the portal
#: holds its own copy in its ported ciphertext.
CLIENT_ID = 'sJ5K_PnRwwN9KxZAcWvVcvz3C4BqiL_1E4DNiTKpo2YMdO3q2U7IhcXI1QcVlbAiZyHWQxfP'

#: The paths under the server's address that immich sends a browser back to
#: after the portal's sign-in: the login page, and the settings page that
#: links an account (immich's OAuth guide, "Prerequisites").
WEB_REDIRECT_PATHS = ('/auth/login', '/user-settings')

#: Where the mobile app is sent back to: its own scheme, which the server
#: hands the portal as it is while `oauth.mobileOverrideEnabled` is off.
MOBILE_REDIRECT = 'app.immich:///oauth-callback'

#: What the server holds fixed of its sign-in: where it sends a browser and
#: the mobile app back to. It takes the scopes and the token endpoint's
#: authentication from the client, in its configuration.
_SIGN_IN = SignIn(paths=WEB_REDIRECT_PATHS, native=(MOBILE_REDIRECT,))

#: The sign-in button's text, the legacy one.
_BUTTON = 'Login with UnlimitedCodeWorks'

#: The relay's account keeps a send-as alias at this address, which Gmail
#: leaves as From.
_MAIL_FROM = f'"kluster immich" <kluster@{conventions.ZONE_PRIMARY}>'

#: The claim of the models, in GiB: 11 GiB of them, with room to download a
#: changed model beside the old one.
_CACHE_GIB = 16

#: The server's unbacked cache claim, in GiB, mounted at `CACHE`.
_SERVER_CACHE_GIB = 2

#: The database's claim, in GiB. It holds 2 GiB: 1.5 GiB of data, and 512 MB of
#: WAL, which the operator keeps (`wal_keep_size`) whatever the archive has
#: taken. The room is 3 GiB: the data doubled, and 1 GiB of WAL between two
#: checkpoints (`max_wal_size`). A smaller one waits until the `Cluster` is
#: made again, since CloudNativePG shrinks no claim.
_DATABASE_GIB = 5

# What each container asks for and is held to: an estimate for the node it runs
# on, until immich's soak reads it there (cluster/migration.md §0 rule 7),
# which cites the legacy container for the shape of its need. Each request is
# what the legacy container ran at. Its memory is the mean working set, rounded
# up to 8 MiB, which stands in for the anonymous memory cluster/nodes.md §4.4
# sizes a request by, since the readings hold no mean of that; it errs high.
# Its CPU is that section's: the 99th percentile of the five-minute rate,
# rounded up to 5m and at no less than 10m. Each limit stands above the peak,
# for what its own comment says it stops. The server and the service are given
# the GPU beside these, by the namespace's request of it.

#: Where and over what the legacy readings the bases below cite were taken.
_LEGACY_IN = "the legacy cluster's Prometheus, `mon/prometheus-prometheus`"
_LEGACY_OVER = 'the 57 days to 2026-12-19, the retention of its store; the throttled share over the last 30 of them'

#: The server's, on the worker. Its mean working set is 1026 MiB and the 99th
#: percentile of its CPU rate 0.888 cores. It idles at a twentieth of a core,
#: and its job queues take it to 7.5 cores over five minutes: thumbnails five
#: at a time, and videos decoded on the CPU. No limit cut that burst in the
#: window, and a limit of 8 cores did hold back a longer one before it, a
#: backlog of media jobs at full concurrency (Aetf/kluster-code
#: `ffb33237cd79`). So the CPU limit stands above both, at three quarters of
#: the worker's cores, and leaves the worker's other pods a quarter to answer
#: on.
#:
#: The memory limit rests on that backlog and not on the window, which holds
#: none like it, so its peak bounds none. At a limit of 4 GiB the backlog killed
#: the legacy server four times in a row, and at 12 GiB memory no longer held it
#: back (Aetf/kluster-code `ca2118a959f4`, `ffb33237cd79`); nothing between was
#: read. A backlog is a working day this limit has to pass, so it is those
#: 12 GiB, three eighths of the worker's memory, until the soak reads one's peak
#: there. It stops a leak from taking the rest.
_SERVER_RESOURCES = Resources(
    Memory(request=1032, limit=12288),
    Cpu(request=890, limit=12000),
    Legacy(
        declared='`immich/immich-server`, `main`: requests cpu 4, memory 4Gi; limits cpu 20, memory 12Gi',
        working_set=4225.0,
        cpu=7.52,
        throttled=0.0,
        kills=0,
        node=LegacyNode.HOMELAB,
        window=_LEGACY_OVER,
        source=_LEGACY_IN,
    ),
)

#: The machine-learning service's, on the worker. Its mean working set is 299
#: MiB and the 99th percentile of its CPU rate 0.127 cores. It runs at that
#: mean until a job loads its models, and then at up to fourteen times that,
#: half of it its own memory and half charged to it beside that. Its CPU comes
#: in bursts far shorter than five minutes: its highest rate is 0.4 cores, and
#: the legacy limit of 8 cut 2.5 % of its periods in its worst hour. The CPU
#: limit is 8 cores, half the worker's, and stops an inference that has fallen
#: back from the GPU to the CPU from taking them all. The memory limit is half
#: as much again as the peak, and stops models loaded and never released.
_ML_RESOURCES = Resources(
    Memory(request=304, limit=6144),
    Cpu(request=130, limit=8000),
    Legacy(
        declared='`immich/immich-machine-learning`, `main`: requests cpu 1, memory 1Gi; limits cpu 8, memory 6Gi',
        working_set=4127.0,
        cpu=0.404,
        throttled=0.1,
        kills=0,
        node=LegacyNode.HOMELAB,
        window=_LEGACY_OVER,
        source=_LEGACY_IN,
    ),
)

#: The database's, which the instance its restore drill recovers takes too,
#: both on the worker by their architecture. The legacy database ran two
#: instances, both on the VPS, and the basis is the busier one's, the larger in
#: every reading: its mean working set is 309 MiB and the 99th percentile of
#: its CPU rate 0.062 cores. Its CPU is the VPS's, a core the worker does not
#: have (cluster/nodes.md §4.4), so the CPU figures do not stand for the worker
#: until it is read there.
#:
#: The CPU limit is what the server's start asks for. There it rebuilds its two
#: vector indexes at once, each on four threads, when the extension is upgraded
#: or a table has outgrown its index's lists
#: (`server/src/repositories/database.repository.ts`, `updateVectorExtension`
#: and `reindexVectorsIfNeeded`, at the pinned v4.0.1), and its startup probe
#: stops it after 300 seconds, so a rebuild that takes longer begins again at
#: every restart. One core would make the eight threads take up to twice as long
#: as two do, and no reading shows that they would end in time. Two cores are an
#: eighth of the worker's, and stop queries that run on from taking more.
#:
#: The memory limit is nearly twice the peak, read under the default settings
#: this instance also runs, and stops backends whose memory grows without end.
_DATABASE_RESOURCES = Resources(
    Memory(request=312, limit=1792),
    Cpu(request=65, limit=2000),
    Legacy(
        declared='`immich/immich-db-b925d327-12`, `postgres`: requests cpu 1, memory 2Gi; limits cpu 2, memory 4Gi',
        working_set=922.0,
        cpu=0.12,
        throttled=0.0,
        kills=0,
        node=LegacyNode.VPS,
        window=_LEGACY_OVER,
        source=_LEGACY_IN,
    ),
)

#: The queue store's (Valkey), on whichever node the scheduler places its pod.
#: Its mean working set is 29 MiB and the 99th percentile of its CPU rate 0.026
#: cores, of the i9, which are no cores of A1 (cluster/nodes.md §4.4). Its CPU
#: follows the queues in bursts: held to a twentieth of a core, it throttles
#: into failed probes whenever they get busy. It runs its commands on one
#: thread, which one core is all the CPU of, so the CPU limit is one core: it
#: leaves the queues' bursts alone, and stops Valkey from taking both of a
#: control plane's two. The memory limit is over twice the peak, and stops
#: queues that grow without end; the kill it ends in loses them, and their jobs
#: re-run.
_REDIS_RESOURCES = Resources(
    Memory(request=32, limit=256),
    Cpu(request=30, limit=1000),
    Legacy(
        declared='`immich/immich-redis-master`, `redis`: requests cpu 100m, memory 128Mi; limits cpu 1, memory 256Mi',
        working_set=95.0,
        cpu=0.048,
        throttled=0.0,
        kills=0,
        node=LegacyNode.HOMELAB,
        window=_LEGACY_OVER,
        source=_LEGACY_IN,
    ),
)

#: The exporter's, beside Valkey. Its mean working set is 23 MiB and the 99th
#: percentile of its CPU rate 0.003 cores, of the i9 as the queue store's are,
#: so on a control plane the same scrape takes another share of a period. The
#: legacy one ran into its 50m CPU limit: it was throttled in 64 % of its
#: periods while its five-minute rate never passed 8m, since its work comes in
#: bursts inside a period. So that limit shows where it stood and not the need,
#: and this one is ten times it, 50 ms of a core in each 100 ms period, an
#: estimate until a reading under it throttles fewer than 5 % of the periods.
#: It stops an exporter that spins. The memory limit is half as much again as
#: the peak, and stops a leak.
_EXPORTER_RESOURCES = Resources(
    Memory(request=24, limit=64),
    Cpu(request=10, limit=500),
    Legacy(
        declared='`immich/immich-redis-master`, `metrics`: requests cpu 10m, memory 32Mi; limits cpu 50m, memory 64Mi',
        working_set=44.0,
        cpu=0.0073,
        throttled=64.0,
        kills=0,
        node=LegacyNode.HOMELAB,
        window=_LEGACY_OVER,
        source=_LEGACY_IN,
    ),
)

#: The server's rollout, which stops the old pod before it starts the new one.
#: The server migrates the database as it starts: its bootstrap runs the
#: migrations, updates the vector extension and drops the ones it no longer
#: uses, all inside `withLock(DatabaseLock.Migrations)`
#: (`server/src/services/database.service.ts`, `onBootstrap`, at the pinned
#: v4.0.1). That lock is a Postgres advisory lock held for the bootstrap alone
#: (`acquireLock` in `server/src/repositories/database.repository.ts`), so it
#: keeps a second start out and not a server already serving. A successor of
#: another version started beside its predecessor would change the schema
#: under it.
_STOP_FIRST = k8s.apps.v1.DeploymentStrategyArgs(type='Recreate')

#: The library the instance preloads: VectorChord's, which refuses to load
#: unless preloaded at server start.
_PRELOAD = ('vchord',)

#: What a `vchord` `ImageVolume` tag looks like: `<semver>-<pg_major>`, e.g. `1.5.0-19`.
_VCHORD_TAG = re.compile(r'^(?P<version>\d+\.\d+\.\d+)-(?P<pg_major>\d+)$')


def _vchord_version(vchord_image: ImagePin, database_image: ImagePin) -> str:
    """The `vchord` extension semver derived from `vchord_image.tag`, verified against `database_image`'s major.

    `vchord_image.tag` has the form `<semver>-<pg_major>` (e.g. `1.5.0-19`) and
    `database_image.tag` starts with `<pg_major>.` (e.g. `19.0-standard-bookworm`).
    Refuses malformed tags or major mismatches before any resource is registered.
    """
    matched = _VCHORD_TAG.fullmatch(vchord_image.tag)
    if matched is None:
        raise ValueError(f'vchord_image tag {vchord_image.tag!r} must have the form <major>.<minor>.<patch>-<pg_major>')
    version, pg_major = matched['version'], matched['pg_major']
    database_major, dot, _ = database_image.tag.partition('.')
    if not dot or database_major != pg_major:
        raise ValueError(
            f'vchord_image {vchord_image.tag!r} targets PostgreSQL {pg_major}, '
            f'which does not match database_image {database_image.tag!r}'
        )
    return version


def _managed_extensions(vchord_version: str) -> tuple[ManagedExtension, ...]:
    """The PostgreSQL extensions reconciled declaratively in `DBNAME`, in dependency order.

    `vector` precedes `vchord` because `vchord.control` requires `vector` and
    CloudNativePG reconciles `Database.spec.extensions` sequentially; `cube`
    precedes `earthdistance` for the same reason. Only `vchord` carries an
    explicit version (derived from `vchord_image.tag`); operand-bundled and
    contrib extensions omit `version` so operand minor bumps never drift
    against the `Database` resource.
    """
    return (
        ManagedExtension('vector'),
        ManagedExtension('vchord', version=vchord_version),
        ManagedExtension('cube'),
        ManagedExtension('earthdistance'),
        ManagedExtension('pg_trgm'),
        ManagedExtension('unaccent'),
        ManagedExtension('uuid-ossp'),
    )


#: What the restore drill checks on the recovered database: immich's assets,
#: and the vector extensions it indexes and searches with.
_DRILL = Drill(table='asset', extensions=('vchord', 'vector'))

#: Who in the namespace calls the API, and why.
_API_CLIENTS = ApiClients(
    reason=("the database's instances keep their cluster's status, and its restore drill recovers a cluster of its own")
)


# -- the configuration -------------------------------------------------------------


def server_configuration(served: str, client: Client, *, issuer: str) -> dict[str, Any]:
    """immich's non-secret settings beyond its defaults, for the server reached at `served` and signing in as `client`.

    `served` is the server's address, `https://<name>`. The OAuth client secret
    is omitted here and supplied separately via `IMMICH_CONFIG_OAUTH_CLIENT_SECRET`.
    """
    return {
        'server': {'externalDomain': served},
        'notifications': {
            'smtp': {
                'enabled': True,
                'from': _MAIL_FROM,
                # The relay serves no certificate and offers no STARTTLS.
                'transport': {'host': exim.HOST, 'port': exim.PORT, 'secure': False, 'ignoreCert': False},
            }
        },
        # Each job's concurrency, for the worker the server runs on.
        'job': {
            # Cheap, and a long backlog follows any bulk import.
            'migration': {'concurrency': 10},
            'thumbnailGeneration': {'concurrency': 5},
            'ocr': {'concurrency': 2},
            'sidecar': {'concurrency': 2},
            # Each one is a full ffmpeg transcode.
            'videoConversion': {'concurrency': 2},
            # A scan of the library on the NAS is bound by its IO, not its CPU.
            'library': {'concurrency': 1},
        },
        'ffmpeg': {
            # QSV on the A380, which the server's pod requests.
            'accel': 'qsv',
            # Software decode: the iGPU's HEVC decoder hung the video engine on
            # 4K60 HEVC from Android phones (`GPU HANG ... in dec0:0:hevc_qsv`),
            # and ffmpeg never recovered from the reset, wedging the queue.
            # Software decode of the same file is fast, so the decoder was never
            # the expensive half; the encoder runs on the GPU. The A380's media
            # engine is a newer generation, on which hardware decode is
            # untried (Aetf/kluster-code#196).
            'accelDecode': False,
            # A 1080p h264 streaming copy, not a second master: the GPU's VP9
            # encoder spent an order of magnitude more bitrate for a quarter of a
            # percent of SSIM, and h264 plays everywhere. A transcode is the only
            # thing a client streams once it exists (immich-app/immich#22727), so
            # 4K stays available by downloading the original.
            'targetResolution': '1080',
            'targetVideoCodec': 'h264',
            # Only h264 originals are left alone.
            'acceptedVideoCodecs': ['h264'],
        },
        'image': {'preview': {'format': 'webp'}, 'extractEmbedded': True},
        'machineLearning': {'clip': {'modelName': 'XLM-Roberta-Large-Vit-B-16Plus'}},
        # immich's own dumps are a convenience copy; the database's backups are
        # barman's, and its restore drill proves them.
        'backup': {'database': {'keepLastAmount': 5}},
        # The first way back from a deletion, ahead of the backup in the archive
        # bucket, so it is held here and not left to the admin interface.
        'trash': {'enabled': True, 'days': _TRASH_DAYS},
        'storageTemplate': {'enabled': True, 'template': '{{y}}/{{y}}-{{MM}}/{{filename}}'},
        'oauth': {
            'enabled': True,
            'issuerUrl': issuer,
            'buttonText': _BUTTON,
            # Accounts are made by hand; the client's policy gates who may reach
            # the callback at all.
            'autoRegister': False,
            'clientId': CLIENT_ID,
            'scope': ' '.join(scope.value for scope in client.scopes),
            'tokenEndpointAuthMethod': client.token_endpoint_auth.value,
        },
        # Every account is linked to a portal identity, so local passwords and
        # passkeys are second ways in. With `passwordLogin.enabled` locked by
        # the configuration file, the recovery from a broken sign-in is turning
        # password login on in it: `immich-admin enable-password-login` writes
        # the database's copy, which the server overrides for any field locked
        # by the configuration file.
        'passwordLogin': {'enabled': False},
        'passkey': {'enabled': False},
    }


# -- the pods --------------------------------------------------------------------------


def _env(name: str, value: pulumi.Input[str]) -> k8s.core.v1.EnvVarArgs:
    return k8s.core.v1.EnvVarArgs(name=name, value=value)


def _secret_env(name: str, selector: k8s.core.v1.SecretKeySelectorArgs) -> k8s.core.v1.EnvVarArgs:
    return k8s.core.v1.EnvVarArgs(name=name, value_from=k8s.core.v1.EnvVarSourceArgs(secret_key_ref=selector))


def _server(
    image: ImagePin,
    *,
    database: Database,
    redis: Store,
    library: storage.NasClaim,
    cache: storage.Claim,
    config: k8s.core.v1.ConfigMap,
    constraints: Constraints,
    issuer: Issuer,
    gpu: GpuRequest,
) -> k8s.core.v1.PodTemplateSpecArgs:
    """The server's pod, started after the database and queue store: the library at `MEDIA`, its cache at `CACHE`, the configuration at `CONFIG_FILE`, the service by name, the issuer at its alias, the GPU."""
    ping = k8s.core.v1.HTTPGetActionArgs(path='/api/server/ping', port='http')
    container = k8s.core.v1.ContainerArgs(
        name='server',
        image=str(image),
        env=[
            _env('IMMICH_CONFIG_FILE', CONFIG_FILE),
            _secret_env('IMMICH_CONFIG_OAUTH_CLIENT_SECRET', CONFIG_SECRET),
            _env('IMMICH_MEDIA_LOCATION', MEDIA),
            _env('IMMICH_CONFIG_MACHINE_LEARNING_URLS', f'http://{ML_SERVICE}:{ML_PORT}'),
            _env('DB_HOSTNAME', database.host),
            _env('DB_PORT', str(database.port)),
            _env('DB_DATABASE_NAME', DBNAME),
            _secret_env('DB_USERNAME', k8s.core.v1.SecretKeySelectorArgs(name=database.owner_secret, key='username')),
            _secret_env('DB_PASSWORD', k8s.core.v1.SecretKeySelectorArgs(name=database.owner_secret, key='password')),
            _env('REDIS_HOSTNAME', redis.host),
            _env('REDIS_PORT', redis.port),
            _secret_env('REDIS_PASSWORD', REDIS_SECRET),
        ],
        ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=SERVER_PORT, protocol='TCP')],
        # The ping answers at once while idle and times out only while the job
        # queue saturates the event loop, so liveness tolerates a slow reply
        # rather than restart the server, and readiness sheds traffic.
        startup_probe=k8s.core.v1.ProbeArgs(http_get=ping, period_seconds=10, timeout_seconds=10, failure_threshold=30),
        readiness_probe=k8s.core.v1.ProbeArgs(http_get=ping, period_seconds=10, timeout_seconds=5, failure_threshold=3),
        liveness_probe=k8s.core.v1.ProbeArgs(http_get=ping, period_seconds=30, timeout_seconds=10, failure_threshold=6),
        resources=gpu.resources(_SERVER_RESOURCES),
        security_context=restricted_container(read_only=False),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='library', mount_path=MEDIA),
            k8s.core.v1.VolumeMountArgs(name='cache', mount_path=CACHE),
            k8s.core.v1.VolumeMountArgs(name='config-file', mount_path=_CONFIG_DIRECTORY, read_only=True),
        ],
    )
    return pod(
        constraints,
        # The relay admits a sender by its label.
        labels={**SERVER_LABELS, **conventions.MAIL_SENDER_LABEL},
        gpu=gpu,
        enable_service_links=False,
        host_aliases=issuer_aliases(issuer),
        init_containers=starts_after(database, redis),
        containers=[container],
        volumes={'library': library, 'cache': cache, 'config-file': config},
    )


def _machine_learning(
    constraints: Constraints, image: ImagePin, cache: storage.Claim, gpu: GpuRequest
) -> k8s.core.v1.PodTemplateSpecArgs:
    """The machine-learning service's pod: its models on their claim, whose node keeps it as the GPU does."""
    ping = k8s.core.v1.HTTPGetActionArgs(path='/ping', port='http')
    container = k8s.core.v1.ContainerArgs(
        name='machine-learning',
        image=str(image),
        env=[
            _env('MACHINE_LEARNING_CACHE_FOLDER', CACHE),
            _env('TRANSFORMERS_CACHE', CACHE),
            _env('HF_XET_CACHE', f'{CACHE}/huggingface-xet'),
            # Matplotlib's default is under a home the pod's user does not have.
            _env('MPLCONFIGDIR', f'{CACHE}/matplotlib-config'),
        ],
        ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=ML_PORT, protocol='TCP')],
        # No model is preloaded, so the service answers once its server is up
        # and downloads each model on the first request that needs it.
        startup_probe=k8s.core.v1.ProbeArgs(http_get=ping, period_seconds=10, failure_threshold=60),
        readiness_probe=k8s.core.v1.ProbeArgs(http_get=ping, period_seconds=10),
        liveness_probe=k8s.core.v1.ProbeArgs(http_get=ping, period_seconds=30, timeout_seconds=10),
        resources=gpu.resources(_ML_RESOURCES),
        security_context=restricted_container(read_only=False),
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='cache', mount_path=CACHE)],
    )
    return pod(
        constraints,
        labels=ML_LABELS,
        gpu=gpu,
        enable_service_links=False,
        containers=[container],
        volumes={'cache': cache},
    )


def _redis(image: ImagePin, exporter_image: ImagePin, constraints: Constraints) -> k8s.core.v1.PodTemplateSpecArgs:
    """The queue store's pod (Valkey): the queues in memory alone, behind the ported password, with its metrics exporter beside it."""
    container = k8s.core.v1.ContainerArgs(
        name='redis',
        image=str(image),
        # No `command` override: Valkey's `tini -- docker-entrypoint.sh`
        # detects the leading `-` in `args` and execs `valkey-server`. The
        # kubelet expands a variable defined in the container's `env`. No
        # snapshot and no append-only file: a lost queue re-runs.
        args=['--requirepass', '$(REDIS_PASSWORD)', '--save', '', '--appendonly', 'no'],
        env=[_secret_env('REDIS_PASSWORD', REDIS_SECRET)],
        ports=[k8s.core.v1.ContainerPortArgs(name='redis', container_port=REDIS_PORT, protocol='TCP')],
        readiness_probe=k8s.core.v1.ProbeArgs(
            tcp_socket=k8s.core.v1.TCPSocketActionArgs(port='redis'), period_seconds=10
        ),
        resources=_REDIS_RESOURCES.requirements(),
        security_context=restricted_container(),
        volume_mounts=[k8s.core.v1.VolumeMountArgs(name='data', mount_path='/data')],
    )
    exporter = k8s.core.v1.ContainerArgs(
        name='exporter',
        image=str(exporter_image),
        env=[
            _env('REDIS_ADDR', f'redis://localhost:{REDIS_PORT}'),
            _secret_env('REDIS_PASSWORD', REDIS_SECRET),
        ],
        ports=[k8s.core.v1.ContainerPortArgs(name='metrics', container_port=REDIS_METRICS, protocol='TCP')],
        readiness_probe=k8s.core.v1.ProbeArgs(
            http_get=k8s.core.v1.HTTPGetActionArgs(path='/health', port='metrics'), period_seconds=30
        ),
        resources=_EXPORTER_RESOURCES.requirements(),
        security_context=restricted_container(),
    )
    return k8s.core.v1.PodTemplateSpecArgs(
        metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(REDIS_LABELS)),
        spec=k8s.core.v1.PodSpecArgs(
            automount_service_account_token=False,
            enable_service_links=False,
            **constraints.pod_fields(),
            security_context=restricted_pod(REDIS_USER, fs_group=REDIS_USER),
            containers=[container, exporter],
            # Its working directory, which it keeps nothing in.
            volumes=[k8s.core.v1.VolumeArgs(name='data', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs())],
        ),
    )


# -- the component -----------------------------------------------------------------------


class Immich(Component, pulumi_type='kluster:apps:Immich'):
    """The photo library: its namespace, database, configuration and storage, its Deployments and its exposure.

    `exposure` is its row of the route census and `client` its row of the
    single sign-on census; `issuer` is the portal's issuer, whose URL the
    configuration names and whose name the server's pod reaches at the issuer's
    addresses (`issuer_aliases`). `server_image`, `ml_image`, `redis_image`,
    `exporter_image`, `database_image`, `vchord_image` and `drill_image` are
    the pins it runs. `redis` and `config` are the ciphertexts
    `kluster.lib.k8s.sealed_ciphertext` reads for the ported Secrets `REDIS`
    and `CONFIG`. `writer_key` is the namespace's sealed writer key of the
    barman family, which the database's archive is written with, and
    `archive_key` the archive bucket's sealed writer key, which the backup of
    the originals is. `fronts` is what the program read for `expose`. The
    providers arrive in `opts`: the Kubernetes provider for the cluster's
    objects, the Cloudflare one for its record, and the AWS one for the
    archive bucket.
    """

    namespace: ApplicationNamespace
    redis_password: crds.bitnami.v1alpha1.SealedSecret
    config: crds.bitnami.v1alpha1.SealedSecret
    config_map: k8s.core.v1.ConfigMap
    gpu: GpuRequest
    archive: ArchiveBucket
    library: storage.NasClaim
    server_cache: storage.Claim
    cache: storage.Claim
    database: Database
    redis: k8s.apps.v1.Deployment
    redis_service: k8s.core.v1.Service
    machine_learning: k8s.apps.v1.Deployment
    ml_service: k8s.core.v1.Service
    server: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        client: Client,
        issuer: Issuer,
        server_image: ImagePin,
        ml_image: ImagePin,
        redis_image: ImagePin,
        exporter_image: ImagePin,
        database_image: ImagePin,
        vchord_image: ImagePin,
        drill_image: ImagePin,
        redis: Ciphertext,
        config: Ciphertext,
        writer_key: Ciphertext,
        archive_key: Ciphertext,
        fronts: InternetPoolMembers,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        refuse_sign_in(client, _SIGN_IN)
        vchord_version = _vchord_version(vchord_image, database_image)
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(
            f'{name}-namespace', name=NAMESPACE, api_clients=_API_CLIENTS, opts=self.child_opts()
        )
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; a value,
        # a claim or the database names its namespace as a string, so its
        # objects wait for it here.
        namespace = self.namespace.namespace.metadata.name
        behind = self.child_opts(depends_on=[self.namespace.namespace])
        self.gpu = gpu_request(f'{name}-gpu', namespace=namespace, opts=self.child_opts())

        self.redis_password = sealed_value(f'{name}-redis-password', REDIS, ciphertext=redis, opts=behind)
        self.config = sealed_value(f'{name}-config', CONFIG, ciphertext=config, opts=behind)
        self.config_map = immutable_config_map(
            f'{name}-config',
            namespace=namespace,
            data={_CONFIG_KEY: json.dumps(server_configuration(client.served, client, issuer=issuer.url), indent=2)},
            opts=self.child_opts(),
        )
        self.archive = ArchiveBucket(
            f'{name}-archive',
            bucket_name=conventions.BUCKET_ARCHIVE,
            retention_days=conventions.BACKUP_VERSION_RETENTION_DAYS,
            repositories=[
                conventions.repo_path(conventions.BackupFamily.VOLSYNC, NAMESPACE, directory) for directory in COPIED
            ],
            opts=self.child_opts(),
        )
        for directory, cache in COPIED.items():
            _ = storage.nas_claim(
                f'{name}-{directory}-copied',
                directory,
                f'{LIBRARY}/{directory}',
                namespace=NAMESPACE,
                read_only=True,
                retention=storage.backed(conventions.PRECIOUS, archive_key),
                cache=cache,
                # Ahead of the bucket's versions, what a copy deletes is gone.
                opts=pulumi.ResourceOptions.merge(behind, pulumi.ResourceOptions(depends_on=[self.archive])),
            )
        self.library = storage.nas_claim(
            f'{name}-library', 'library', LIBRARY, namespace=NAMESPACE, read_only=False, opts=behind
        )
        self.server_cache = storage.claim(
            f'{name}-server-cache',
            'server-cache',
            _SERVER_CACHE_GIB,
            storage.off("the server's cache, which it rebuilds"),
            namespace=NAMESPACE,
            uid=USER,
            opts=behind,
        )
        self.cache = storage.claim(
            f'{name}-cache',
            'cache',
            _CACHE_GIB,
            storage.off('the models, which the service downloads again'),
            namespace=NAMESPACE,
            uid=USER,
            opts=behind,
        )
        self.database = database(
            f'{name}-database',
            DATABASE,
            _DATABASE_GIB,
            conventions.PRECIOUS,
            namespace=NAMESPACE,
            image=database_image,
            dbname=DBNAME,
            origin=OwnArchive(),
            # The worker's, where its data directory and its archive are
            # written.
            architecture='amd64',
            resources=_DATABASE_RESOURCES,
            constraints=self.constraints,
            writer_key=writer_key,
            drill=_DRILL,
            drill_image=drill_image,
            server_name=DATABASE_SERVER,
            shared_preload_libraries=_PRELOAD,
            extensions=(ExtensionImage('vchord', vchord_image),),
            managed_extensions=_managed_extensions(vchord_version),
            opts=behind,
        )

        self.redis = self._deployment(
            f'{name}-redis',
            REDIS_SERVICE,
            REDIS_LABELS,
            _redis(redis_image, exporter_image, self.constraints),
            namespace=namespace,
            strategy=None,
            reload=True,
        )
        self.redis_service = self._service(f'{name}-redis', REDIS_SERVICE, REDIS_LABELS, REDIS_PORT, 'redis', namespace)
        queues = Store(service=self.redis_service, workload=self.redis)
        self.machine_learning = self._deployment(
            f'{name}-machine-learning',
            ML_SERVICE,
            ML_LABELS,
            _machine_learning(self.constraints, ml_image, self.cache, self.gpu),
            namespace=namespace,
            strategy=None,
        )
        self.ml_service = self._service(f'{name}-machine-learning', ML_SERVICE, ML_LABELS, ML_PORT, 'http', namespace)
        self.server = self._deployment(
            f'{name}-server',
            SERVER_SERVICE,
            SERVER_LABELS,
            _server(
                server_image,
                database=self.database,
                redis=queues,
                library=self.library,
                cache=self.server_cache,
                config=self.config_map,
                constraints=self.constraints,
                issuer=issuer,
                gpu=self.gpu,
            ),
            namespace=namespace,
            strategy=_STOP_FIRST,
            reload=True,
        )
        self.service = self._service(f'{name}-server', SERVER_SERVICE, SERVER_LABELS, SERVER_PORT, 'http', namespace)
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=Backend(service=self.service.metadata.name, port=SERVER_PORT),
            selector=None,
            fronts=fronts,
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _deployment(
        self,
        resource_name: str,
        name: str,
        selector: Mapping[str, str],
        template: k8s.core.v1.PodTemplateSpecArgs,
        *,
        namespace: pulumi.Input[str],
        strategy: k8s.apps.v1.DeploymentStrategyArgs | None,
        reload: bool = False,
    ) -> k8s.apps.v1.Deployment:
        """One replica of `template`'s pod, rolled by Reloader where it reads a Secret at its start.

        `strategy` is how it rolls, each Deployment's own: `None` is the
        Deployment's default, the successor started beside its predecessor.
        """
        return k8s.apps.v1.Deployment(
            resource_name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=name,
                namespace=namespace,
                annotations={'reloader.stakater.com/auto': 'true'} if reload else None,
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                strategy=strategy,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(selector)),
                template=template,
            ),
            opts=self.child_opts(),
        )

    def _service(
        self,
        resource_name: str,
        name: str,
        selector: Mapping[str, str],
        port: int,
        target: str,
        namespace: pulumi.Input[str],
    ) -> k8s.core.v1.Service:
        return k8s.core.v1.Service(
            resource_name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=name, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(selector),
                ports=[k8s.core.v1.ServicePortArgs(name=target, port=port, target_port=target, protocol='TCP')],
            ),
            opts=self.child_opts(),
        )
