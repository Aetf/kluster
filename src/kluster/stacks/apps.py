"""The `apps` stack: the applications and everything that travels with them.

Each app component owns its namespace, workload, storage and backups, its
exposure (routes, gateways) and its DNS records — the contract in
docs/declarative/workloads.md. This is the daily driver: most deployments
touch only this stack, which is why it reaches nothing on the LAN. It reaches
the cluster, for the applications, and Cloudflare, for the public records that
are declared beside each of them (dns.md §1); the split-horizon rewrites its
routes imply are applied by `dns`, from the same plain-data declaration (dns.md
§3).

What the program builds is the providers every application is declared
through: the Kubernetes and the Cloudflare ones, each opened with a credential
in this stack's own configuration, and the random one, which reads none; the
two reads across a StackReference its applications are handed; and each
application's component, wired here as it lands (sources-of-truth.md §3) and
handed the providers, its sealed values, and, where it is exposed, its
`Exposure` and both reads, as one value
(`kluster.components.apps.exposure.Fronts`). The reads:

-   the addresses of a raw port's `internet` fronts, which are `physical`'s
    outputs -- the `internet` pool's members and the worker's GUA -- each
    read so that anything but an address stops the run
    (`kluster.lib.stack_addresses`, rfc-008 §4.1);
-   each zone's Cloudflare identifier, the `dns` stack's `zone_ids`, which an
    application's public records are declared in (rfc-007 §3.1, dns.md §1),
    read so that its absence stops the run naming it, and a zone a record is
    in and the mapping lacks stops it naming the zone
    (`kluster.components.apps.exposure.public_records`).

The applications wired are Wave A1's, the mail relay and the portal
(rfc-008 §5.2), and Wave A2's: the blog, the expense splitter, the
homeserver, the NAS's syncthing instance with the WebDAV server beside it,
and the discovery server (rfc-008 §5.3), and hath, the Hentai@Home client,
which serves from the cluster (rfc-008 §5.4). Of Wave B, every
application is wired but Grafana, which `k8s-base` declares (rfc-008 §5.5): a
relay for each row of the census that names a device (`DEVICES`); the doors;
and the three with a store of their own, golinks, emailproxy and spoolman. Of
Wave C, immich, jellyfin and shoko are wired (rfc-008 §5.6), and of Wave D
qbittorrent, with seedwatch in its namespace (rfc-008 §5.7). Of no wave are
two the legacy cluster does not run. The memory service signs nobody in, and
takes a call that carries a token of the portal's, whose issuer it is handed
with the pods that serve it. The library shares the media on the NAS with
people outside the home, and runs the WebDAV server's image, by its pin. An
application that signs in through the portal is handed its client of
`conventions.sso.CLIENTS`, which is named after it as its row of
`conventions.routes.EXPOSURES` is, and the portal's issuer, which the
homeserver takes with the portal's workload, since its pod starts after the
portal (`kluster.components.apps.startup.SignInPortal`); the blog is
handed the homeserver's client, which the Matrix delegation it serves
names. A sealed value is a plain value of this
stack's configuration, under the one key `conventions.sealed.CONFIG_KEY`, read out
per value by its census row or its ported Secret
(`kluster.lib.k8s.sealed_ciphertext`) and handed to the component that
declares it (rfc-007 §6.2); one the stack does not hold stops the run,
naming it. The rows the program hands out are those of the applications
`NAMESPACES` names. From them it holds that no two publish one name
(`kluster.components.apps.exposure.published_once`), and derives the
namespaces whose routes the gate guards, those whose rows carry a gate, which
the portal's grant names. **The GPU
canary is declared beside the applications, whether or not one of them uses
the GPU** (`kluster.components.gpu.canary`), so a GPU that cannot do its
consumers' work is found ahead of them. It runs in immich's images, immich
being the consumer that goes on serving without the GPU. The
Kubernetes provider is opened with the
cluster-admin kubeconfig, which `credentials derived sync --only kubeconfig`
copies there out of the `physical` stack's state, a StackReference being unable
to carry a secret across `physical`'s own passphrase (rfc-005 §5.1); it is read
so that anything but a kubeconfig stops the run (rfc-007 §3.1,
`kluster.lib.k8s.kubeconfig_from`). The Cloudflare provider is opened with the
zones token, the credential the `dns` stack opens its provider with too
(credentials.md §3).
"""

from __future__ import annotations

from collections.abc import Mapping

import pulumi
import pulumi_cloudflare as cloudflare
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.components.apps import (
    Fronts,
    authelia,
    blog,
    doors,
    emailproxy,
    exim,
    golinks,
    hath,
    immich,
    jellyfin,
    library,
    matrix,
    memhub,
    qbittorrent,
    shoko,
    splitpro,
    spoolman,
    stdiscosrv,
    syncthing,
)
from kluster.components.apps.authelia import Authelia
from kluster.components.apps.device import DeviceRelay
from kluster.components.apps.emailproxy import EmailProxy
from kluster.components.apps.exim import Exim
from kluster.components.apps.exposure import published_once
from kluster.components.apps.golinks import Golinks
from kluster.components.apps.hath import Hath
from kluster.components.apps.immich import Immich
from kluster.components.apps.jellyfin import Jellyfin
from kluster.components.apps.library import Library
from kluster.components.apps.matrix import Matrix
from kluster.components.apps.memhub import Memhub
from kluster.components.apps.qbittorrent import Qbittorrent
from kluster.components.apps.qbittorrent.seedwatch import Policy, Tracker
from kluster.components.apps.shoko import Shoko
from kluster.components.apps.splitpro import SplitPro
from kluster.components.apps.spoolman import Spoolman
from kluster.components.apps.startup import SignInPortal
from kluster.components.apps.stdiscosrv import Stdiscosrv
from kluster.components.apps.syncthing import Syncthing, webdav
from kluster.components.apps.syncthing.webdav import WebDav
from kluster.components.cilium import internet_pool_members
from kluster.components.gpu.canary import GpuCanary
from kluster.lib import stack_addresses, stacks
from kluster.lib.k8s import KUBECONFIG_KEY, Ciphertext, kubeconfig_from, sealed_ciphertext
from kluster.lib.versions import versions

#: The applications wired here. An exposed one's name is the key of its row of
#: `conventions.routes.EXPOSURES`.
EXIM = 'exim'
AUTHELIA = 'authelia'
BLOG = 'blog'
SPLITPRO = 'splitpro'
MATRIX = 'matrix'
SYNCTHING = 'syncthing'
WEBDAV = 'webdav'
STDISCOSRV = 'stdiscosrv'
HATH = 'hath'
DOORS = 'doors'
GOLINKS = 'golinks'
EMAILPROXY = 'emailproxy'
SPOOLMAN = 'spoolman'
IMMICH = 'immich'
JELLYFIN = 'jellyfin'
SHOKO = 'shoko'
QBITTORRENT = 'qbittorrent'
SEEDWATCH = 'seedwatch'
MEMHUB = 'memhub'
LIBRARY = 'library'

#: The applications that are a device at home, each answered by a relay to it
#: (`DeviceRelay`): every exposure of the census that names a device. Today
#: they are Home Assistant's, the UPS card's and thread-dashboard's.
DEVICES = tuple(key for key, exposure in conventions.routes.EXPOSURES.items() if exposure.device is not None)

#: Each exposed application wired here, and the namespace its component
#: declares. The program takes a row of the census out of these alone, so an
#: application wired with no entry stops the run at the lookup of its row, and
#: what the program derives from the rows it wires covers every one of them.
NAMESPACES: Mapping[str, str] = {
    AUTHELIA: authelia.NAMESPACE,
    BLOG: blog.NAME,
    SPLITPRO: splitpro.NAMESPACE,
    MATRIX: matrix.NAMESPACE,
    SYNCTHING: syncthing.NAME,
    WEBDAV: webdav.NAME,
    STDISCOSRV: stdiscosrv.NAME,
    HATH: hath.NAMESPACE,
    DOORS: doors.NAME,
    # A relay's namespace is named after its row.
    **{device: device for device in DEVICES},
    GOLINKS: golinks.NAME,
    EMAILPROXY: emailproxy.NAMESPACE,
    SPOOLMAN: spoolman.NAME,
    IMMICH: immich.NAMESPACE,
    JELLYFIN: jellyfin.NAME,
    SHOKO: shoko.NAME,
    QBITTORRENT: qbittorrent.NAME,
    # The torrent server's component declares it, in that server's namespace.
    SEEDWATCH: qbittorrent.NAME,
    MEMHUB: memhub.NAME,
    LIBRARY: library.NAME,
}

#: The devices the NAS's syncthing instance drops from the configuration it
#: keeps: the legacy cloud replica, `Aetf-Arch-VPS`, which goes with Wave A2
#: (rfc-008 §5.3). A device ID is the hash of the device's certificate, an
#: identifier and no secret.
RETIRED_DEVICES = ('D7JNTDE-HPOQNUH-E6634MO-L6CIYFS-KT2DK4C-FD7XA3M-S575FBE-H7RKYQT',)

#: What seedwatch manages, and when a torrent is done seeding, as the operator
#: sets it: the categories the server's completion hook links into the media
#: library, for which alone a lost link says that nothing holds the file any
#: more.
SEEDWATCH_POLICY = Policy(
    managed_categories=('动漫', '剧场版', '剧集', '电影'),
    grace_hours=24,
    interval_minutes=60,
    # A pass tags no torrent and deletes none, and reports what it would. It
    # is held on until the operator has compared the first report here with the
    # legacy unit's, read before it stopped, the categories and the link counts
    # included (cluster/migration.md §2, Wave D).
    dry_run=True,
    default_ratio=4.0,
    trackers={'m-team.cc': Tracker(ratio=4.0), 'byr.pt': Tracker(ratio=1.0)},
)

#: The GPU canary's name.
GPU_CANARY = 'gpu-canary'


async def main() -> None:
    config = pulumi.Config()

    # Read so that anything but a kubeconfig stops the run, for the reason
    # `k8s_base` gives.
    kubernetes = k8s.Provider(
        f'{conventions.CLUSTER_NAME}-kubernetes',
        kubeconfig=kubeconfig_from(config.get_secret(KUBECONFIG_KEY)),
        # A moved address is the same cluster; `k8s_base` says what this holds and what it gives up.
        cluster_identifier=conventions.CLUSTER_NAME,
        # The SDK copies `PULUMI_K8S_UPSERT_EXISTING_OBJECTS` into the input, and the plugin reads the variable itself.
        # It is a switch of the one run that sets it (`make-again`), so the state keeps none of it.
        opts=pulumi.ResourceOptions(ignore_changes=['upsertExistingObjects']),
    )

    # One provider for every zone, as in `dns`: the token is scoped to the
    # installation's zones as a set, so it belongs to the program rather than
    # to any one application's component (rfc-002 §8.1).
    zones = cloudflare.Provider(
        f'{conventions.CLUSTER_NAME}-cloudflare',
        api_token=config.require_secret(conventions.CLOUDFLARE_API_TOKEN),
    )
    # The random provider reads no configuration; it is explicit because this
    # stack's file disables every package's default provider it uses. A backed
    # claim draws its repository's password through it.
    generator = random.Provider(f'{conventions.CLUSTER_NAME}-random')
    opts = pulumi.ResourceOptions(providers=[kubernetes, zones, generator])

    fronts = _fronts(stacks.reference(conventions.STACK_NAMES.physical), stacks.reference(conventions.STACK_NAMES.dns))

    # Each sealed value is read so that an absent one stops the run, naming it.
    sealed = config.get_object(conventions.sealed.CONFIG_KEY)

    exposures = {application: conventions.routes.EXPOSURES[application] for application in NAMESPACES}
    published_once(exposures.values())
    issuer = conventions.sso.issuer(exposures[AUTHELIA])
    portal = Authelia(
        AUTHELIA,
        exposure=exposures[AUTHELIA],
        image=versions.image['authelia'],
        redis_image=versions.image['authelia-redis'],
        canary_image=versions.image['auth-canary'],
        target_image=versions.image['auth-canary-target'],
        secrets=sealed_ciphertext(authelia.SECRETS, sealed),
        config_secrets=sealed_ciphertext(authelia.CONFIG_SECRETS, sealed),
        connector_secrets=sealed_ciphertext(conventions.sealed.CONNECTOR_SECRETS, sealed),
        storage_key=sealed_ciphertext(conventions.sealed.AUTHELIA_STORAGE_KEY, sealed),
        writer_key=_writer_key(authelia.NAMESPACE, sealed),
        gated=[
            NAMESPACES[application]
            for application, exposure in exposures.items()
            if any(authelia.gated_routes(exposure))
        ],
        fronts=fronts,
        opts=opts,
    )
    photos = Immich(
        IMMICH,
        exposure=exposures[IMMICH],
        client=conventions.sso.client_of(IMMICH),
        issuer=issuer,
        server_image=versions.image['immich-server'],
        ml_image=versions.image['immich-machine-learning'],
        redis_image=versions.image['immich-redis'],
        exporter_image=versions.image['immich-redis-exporter'],
        database_image=versions.image['immich-database'],
        drill_image=versions.image['database-restore-drill'],
        redis=sealed_ciphertext(immich.REDIS, sealed),
        config=sealed_ciphertext(immich.CONFIG, sealed),
        writer_key=_writer_key(immich.NAMESPACE, sealed, conventions.BackupFamily.BARMAN),
        fronts=fronts,
        opts=opts,
    )
    (discovery,) = exposures[STDISCOSRV].ports
    _ = [
        Exim(
            EXIM,
            image=versions.image['exim'],
            exporter=versions.image['exim-exporter'],
            smtp=sealed_ciphertext(exim.SMTP, sealed),
            dkim=sealed_ciphertext(conventions.sealed.DKIM_EXIM, sealed),
            opts=opts,
        ),
        portal,
        blog.blog(
            exposure=exposures[BLOG],
            matrix=conventions.sso.client_of(MATRIX),
            image=versions.image['static-site'],
            sync=versions.image['static-site-git-sync'],
            fronts=fronts,
            opts=opts,
        ),
        SplitPro(
            SPLITPRO,
            exposure=exposures[SPLITPRO],
            client=conventions.sso.client_of(SPLITPRO),
            issuer=issuer,
            image=versions.image['splitpro'],
            database_image=versions.image['splitpro-database'],
            drill_image=versions.image['database-restore-drill'],
            auth=sealed_ciphertext(splitpro.AUTH, sealed),
            database_writer_key=_writer_key(splitpro.NAMESPACE, sealed, conventions.BackupFamily.BARMAN),
            receipts_writer_key=_writer_key(splitpro.NAMESPACE, sealed),
            fronts=fronts,
            opts=opts,
        ),
        Matrix(
            MATRIX,
            exposure=exposures[MATRIX],
            client=conventions.sso.client_of(MATRIX),
            portal=SignInPortal(issuer=issuer, workload=portal.deployment),
            image=versions.image['matrix'],
            oidc=sealed_ciphertext(matrix.OIDC, sealed),
            writer_key=_writer_key(matrix.NAMESPACE, sealed),
            fronts=fronts,
            opts=opts,
        ),
        Syncthing(
            SYNCTHING,
            exposure=exposures[SYNCTHING],
            discovery=discovery,
            retired_devices=RETIRED_DEVICES,
            image=versions.image['syncthing'],
            config_image=versions.image['syncthing-config'],
            writer_key=_writer_key(syncthing.NAME, sealed),
            fronts=fronts,
            opts=opts,
        ),
        WebDav(
            WEBDAV,
            exposure=exposures[WEBDAV],
            image=versions.image['webdav'],
            writer_key=_writer_key(webdav.NAME, sealed),
            fronts=fronts,
            opts=opts,
        ),
        Stdiscosrv(
            STDISCOSRV,
            exposure=exposures[STDISCOSRV],
            # The NAS's instance announces to it from inside the cluster.
            announcers=conventions.PolicyPeer(namespace=syncthing.NAME, labels=syncthing.LABELS),
            image=versions.image['stdiscosrv'],
            fronts=fronts,
            opts=opts,
        ),
        Hath(
            HATH,
            exposure=exposures[HATH],
            image=versions.image['hath'],
            exporter=versions.image['hath-exporter'],
            login=sealed_ciphertext(hath.PORTED, sealed),
            fronts=fronts,
            opts=opts,
        ),
        doors.doors(exposure=exposures[DOORS], image=versions.image['static-site'], fronts=fronts, opts=opts),
        *(
            DeviceRelay(
                device,
                exposure=exposures[device],
                image=versions.image['device-relay'],
                fronts=fronts,
                opts=opts,
            )
            for device in DEVICES
        ),
        Golinks(
            GOLINKS,
            exposure=exposures[GOLINKS],
            image=versions.image['golinks'],
            writer_key=_writer_key(golinks.NAME, sealed),
            fronts=fronts,
            opts=opts,
        ),
        EmailProxy(
            EMAILPROXY,
            exposure=exposures[EMAILPROXY],
            image=versions.image['emailproxy'],
            config=sealed_ciphertext(emailproxy.PORTED, sealed),
            writer_key=_writer_key(emailproxy.NAMESPACE, sealed),
            fronts=fronts,
            opts=opts,
        ),
        Spoolman(
            SPOOLMAN,
            exposure=exposures[SPOOLMAN],
            image=versions.image['spoolman'],
            writer_key=_writer_key(spoolman.NAME, sealed),
            fronts=fronts,
            opts=opts,
        ),
        photos,
        Memhub(
            MEMHUB,
            exposure=exposures[MEMHUB],
            issuer=issuer,
            portal=conventions.PolicyPeer(namespace=authelia.NAMESPACE, labels=authelia.LABELS),
            image=versions.image['memhub'],
            fronts=fronts,
            opts=opts,
        ),
        Jellyfin(
            JELLYFIN,
            exposure=exposures[JELLYFIN],
            client=conventions.sso.client_of(JELLYFIN),
            issuer=issuer,
            image=versions.image['jellyfin'],
            iptv_image=versions.image['iptv'],
            writer_key=_writer_key(jellyfin.NAME, sealed),
            fronts=fronts,
            opts=opts,
        ),
        Shoko(
            SHOKO,
            exposure=exposures[SHOKO],
            image=versions.image['shoko'],
            writer_key=_writer_key(shoko.NAME, sealed),
            fronts=fronts,
            opts=opts,
        ),
        Qbittorrent(
            QBITTORRENT,
            exposure=exposures[QBITTORRENT],
            seedwatch_exposure=exposures[SEEDWATCH],
            policy=SEEDWATCH_POLICY,
            image=versions.image['qbittorrent'],
            seedwatch_image=versions.image['seedwatch'],
            api_key=sealed_ciphertext(conventions.sealed.QBITTORRENT_API_KEY, sealed),
            writer_key=_writer_key(qbittorrent.NAME, sealed),
            fronts=fronts,
            opts=opts,
        ),
        Library(LIBRARY, exposure=exposures[LIBRARY], image=versions.image['webdav'], fronts=fronts, opts=opts),
    ]
    _ = GpuCanary(
        GPU_CANARY,
        video_image=versions.image['immich-server'],
        compute_image=versions.image['immich-machine-learning'],
        after=[photos],
        opts=opts,
    )


def _writer_key(
    namespace: str, sealed: object, family: conventions.BackupFamily = conventions.BackupFamily.VOLSYNC
) -> Ciphertext:
    """The ciphertext of `namespace`'s sealed writer key of `family`, as the stack holds it."""
    return sealed_ciphertext(conventions.sealed.writer_key(namespace, family), sealed)


def _fronts(physical: pulumi.StackReference, dns: pulumi.StackReference) -> Fronts:
    """What an exposure reads of other stacks: the `internet` fronts' addresses out of `physical`, and `dns`'s zone identifiers.

    The addresses are the only outputs this program reads across the physical
    stack's reference, each refused unless it is an address, and each is a
    machine fact a Service is declared at (style/pulumi.md, "Layering"): the
    `internet` pool's members, as `k8s-base` reads them, and the worker's GUA,
    beside its IPv4, which is a convention. The zone identifiers are a plain
    output, which every stack sharing the stack passphrase decrypts; each
    record reads the zone it is in out of them.
    """
    return Fronts(
        internet=internet_pool_members(physical),
        worker_gua=stack_addresses.address(physical, conventions.PHYSICAL_OUTPUTS.worker_gua, 6),
        zone_ids=dns.require_output(conventions.DNS_OUTPUTS.zone_ids),
    )
