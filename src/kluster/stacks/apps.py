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
and the discovery server (rfc-008 §5.3). hath serves from the cluster, wired
at its stage (rfc-008 §5.4), `HATH_STAGE`: the final pass of its cache's seed,
which the apply waits for, and its client at one replica, started behind it.
The stage, the seed and the NAS claim it copies from, the migration's layer of
hath's component, are declared until hath's cut. Of Wave B, every
application is wired but Grafana, which `k8s-base` declares (rfc-008 §5.5): a
relay for each row of the census that names a device (`DEVICES`); the doors;
and the three with a store of their own, golinks, emailproxy and spoolman. An
application that signs in through the portal is handed its client of
`conventions.sso.CLIENTS`, which is named after it as its row of
`conventions.routes.EXPOSURES` is, and the portal's issuer; the blog is
handed the homeserver's client, which the Matrix delegation it serves
names. A sealed value is a plain value of this
stack's configuration, under the one key `conventions.sealed.CONFIG_KEY`, read out
per value by its census row or its ported Secret
(`kluster.lib.k8s.sealed_ciphertext`) and handed to the component that
declares it (rfc-007 §6.2); one the stack does not hold stops the run,
naming it. No two exposures the program wires publish one name
(`kluster.components.apps.exposure.published_once`). **The GPU
canary goes with the GPU's consumers**: the program declares it once, when a
component it wires uses the GPU, and not while none does
(`kluster.components.gpu.canary`). The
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

import pulumi
import pulumi_cloudflare as cloudflare
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.components.apps import (
    Fronts,
    authelia,
    emailproxy,
    exim,
    golinks,
    hath,
    matrix,
    splitpro,
    spoolman,
    syncthing,
)
from kluster.components.apps.authelia import Authelia
from kluster.components.apps.blog import blog
from kluster.components.apps.device import DeviceRelay
from kluster.components.apps.doors import doors
from kluster.components.apps.emailproxy import EmailProxy
from kluster.components.apps.exim import Exim
from kluster.components.apps.exposure import published_once
from kluster.components.apps.golinks import Golinks
from kluster.components.apps.hath import Hath, Stage
from kluster.components.apps.matrix import Matrix
from kluster.components.apps.splitpro import SplitPro
from kluster.components.apps.spoolman import Spoolman
from kluster.components.apps.stdiscosrv import Announcers, Stdiscosrv
from kluster.components.apps.storage import SpotRestoreImages
from kluster.components.apps.syncthing import Syncthing, webdav
from kluster.components.apps.syncthing.webdav import WebDav
from kluster.components.cilium import internet_pool_members
from kluster.components.gpu import uses_gpu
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

#: The applications that are a device at home, each answered by a relay to it
#: (`DeviceRelay`): every exposure of the census that names a device. Today
#: they are Home Assistant's, the UPS card's and thread-dashboard's.
DEVICES = tuple(key for key, exposure in conventions.routes.EXPOSURES.items() if exposure.device is not None)

#: hath's stage, the migration's layer of its component, declared with the seed
#: and the NAS claim until hath's cut: the final pass, which copies the legacy
#: client's cache once the legacy client is gone, is waited for, and the client,
#: at one replica, starts behind it and serves from the cluster (rfc-008 §5.4).
HATH_STAGE = Stage('final', final=True)

#: The devices the NAS's syncthing instance drops from the configuration it
#: keeps: the legacy cloud replica, `Aetf-Arch-VPS`, which goes with Wave A2
#: (rfc-008 §5.3). A device ID is the hash of the device's certificate, an
#: identifier and no secret.
RETIRED_DEVICES = ('D7JNTDE-HPOQNUH-E6634MO-L6CIYFS-KT2DK4C-FD7XA3M-S575FBE-H7RKYQT',)

#: The GPU canary's name, and the key of the image pin its run is a script in.
GPU_CANARY = 'gpu-canary'


async def main() -> None:
    config = pulumi.Config()

    # Read so that anything but a kubeconfig stops the run, for the reason
    # `k8s_base` gives.
    kubernetes = k8s.Provider(
        f'{conventions.CLUSTER_NAME}-kubernetes',
        kubeconfig=kubeconfig_from(config.get_secret(KUBECONFIG_KEY)),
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
    # The images every backed claim's weekly spot-restore runs.
    spot_restore = SpotRestoreImages(mover=versions.image['volsync-mover'], judge=versions.image['volume-judge'])

    exposures = conventions.routes.EXPOSURES
    published_once(
        exposures[application]
        for application in (
            AUTHELIA,
            BLOG,
            SPLITPRO,
            MATRIX,
            SYNCTHING,
            WEBDAV,
            STDISCOSRV,
            HATH,
            DOORS,
            *DEVICES,
            GOLINKS,
            EMAILPROXY,
            SPOOLMAN,
        )
    )
    issuer = conventions.sso.issuer(exposures[AUTHELIA])
    (discovery,) = exposures[STDISCOSRV].ports
    wired = [
        Exim(
            EXIM,
            image=versions.image['exim'],
            smtp=sealed_ciphertext(exim.SMTP, sealed),
            dkim=sealed_ciphertext(conventions.sealed.DKIM_EXIM, sealed),
            opts=opts,
        ),
        Authelia(
            AUTHELIA,
            exposure=exposures[AUTHELIA],
            image=versions.image['authelia'],
            redis_image=versions.image['authelia-redis'],
            canary_image=versions.image['auth-canary'],
            target_image=versions.image['auth-canary-target'],
            secrets=sealed_ciphertext(authelia.SECRETS, sealed),
            config_secrets=sealed_ciphertext(authelia.CONFIG_SECRETS, sealed),
            storage_key=sealed_ciphertext(conventions.sealed.AUTHELIA_STORAGE_KEY, sealed),
            writer_key=_writer_key(authelia.NAMESPACE, sealed),
            spot_restore=spot_restore,
            # The namespaces of the routes the program wires behind a gate.
            gated=(syncthing.NAME, webdav.NAME, spoolman.NAME),
            fronts=fronts,
            opts=opts,
        ),
        blog(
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
            spot_restore=spot_restore,
            fronts=fronts,
            opts=opts,
        ),
        Matrix(
            MATRIX,
            exposure=exposures[MATRIX],
            client=conventions.sso.client_of(MATRIX),
            issuer=issuer,
            image=versions.image['matrix'],
            oidc=sealed_ciphertext(matrix.OIDC, sealed),
            writer_key=_writer_key(matrix.NAMESPACE, sealed),
            spot_restore=spot_restore,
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
            spot_restore=spot_restore,
            fronts=fronts,
            opts=opts,
        ),
        WebDav(
            WEBDAV,
            exposure=exposures[WEBDAV],
            image=versions.image['webdav'],
            writer_key=_writer_key(webdav.NAME, sealed),
            spot_restore=spot_restore,
            fronts=fronts,
            opts=opts,
        ),
        Stdiscosrv(
            STDISCOSRV,
            exposure=exposures[STDISCOSRV],
            # The NAS's instance announces to it from inside the cluster.
            announcers=Announcers(namespace=syncthing.NAME, labels=syncthing.LABELS),
            image=versions.image['stdiscosrv'],
            fronts=fronts,
            opts=opts,
        ),
        Hath(
            HATH,
            exposure=exposures[HATH],
            image=versions.image['hath'],
            login=sealed_ciphertext(hath.PORTED, sealed),
            stage=HATH_STAGE,
            fronts=fronts,
            opts=opts,
        ),
        doors(exposure=exposures[DOORS], image=versions.image['static-site'], fronts=fronts, opts=opts),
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
            spot_restore=spot_restore,
            fronts=fronts,
            opts=opts,
        ),
        EmailProxy(
            EMAILPROXY,
            exposure=exposures[EMAILPROXY],
            image=versions.image['emailproxy'],
            config=sealed_ciphertext(emailproxy.PORTED, sealed),
            writer_key=_writer_key(emailproxy.NAMESPACE, sealed),
            spot_restore=spot_restore,
            fronts=fronts,
            opts=opts,
        ),
        Spoolman(
            SPOOLMAN,
            exposure=exposures[SPOOLMAN],
            image=versions.image['spoolman'],
            writer_key=_writer_key(spoolman.NAME, sealed),
            spot_restore=spot_restore,
            fronts=fronts,
            opts=opts,
        ),
    ]
    if any(uses_gpu(component) for component in wired):
        _ = GpuCanary(GPU_CANARY, image=versions.image[GPU_CANARY], opts=opts)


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
