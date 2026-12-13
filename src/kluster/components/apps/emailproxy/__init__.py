"""emailproxy: IMAP for a client with no OAuth, over Gmail's XOAUTH2 (rfc-008 §5.5).

`email-oauth2-proxy` takes a client's IMAP login by password and signs in
to Gmail's IMAP for it with an OAuth token, so Home Assistant's mail integration
and the host's jobs watch a mailbox with no app password. It is reached at a
raw port on TCP, the `imap` row at the LAN VIP, whose allow admits clients on
that port alone.

**It serves TLS itself**, since Home Assistant's integration speaks IMAP over
TLS and nothing else, on a certificate from the cluster's issuer
(`kluster.components.certificates.ISSUER`) for each name the port is dialed at
(`dialed_names`), as the discovery server's is. A client checks it against the
public roots, as it would any server's, so it needs no anchor of this
installation's. That certificate is issued per name and logged, so the names
such a port is dialed at are public, home-only ones included
(declarative/dns.md §4 item 2).

**The configuration is the ported Secret's**, `PORTED`: the legacy Secret's
ciphertext, sealed namespace-wide to the legacy proxy's namespace, which the
stack's configuration holds under the Secret's name and its data keys
(declarative/workloads.md §5). The account and the OAuth client are sealed; the
rest of the file is the program's, rendered from `templates/emailproxy.config.j2`
around the sealed keys (`kluster.lib.k8s.sealed_value`). That is why the
namespace is the legacy proxy's.

**The token cache is the claim's**, backed up under `STANDARD`, so the account
needs no fresh consent after a move or a restore. The proxy encrypts each token
with the password the client presents, and a login whose password does not open
the cache is refused with the cache left as it was (the template's
`[emailproxy]` section), so the clients' password changes only with no proxy
running: the account's tokens are removed from the cache and the account is
authorized afresh (below), since a running proxy writes the cache back whole
from memory, when it exits as well. One process writes the cache, so a rollout
stops the old pod before it starts the new one.
The pod declares nothing that holds it to a site, so the scheduler places it
wherever it fits (`kluster.lib.k8s.UNCONSTRAINED`); its claim keeps it to the
claim's node once bound, and it writes in the claim's blockio class.

**Authorizing the account afresh**, when its refresh token is revoked or its
tokens are removed, is a browser's. The proxy serves its authorization page in the pod on
`AUTHORIZATION_PORT`, at the loopback address the OAuth client allows, and the
browser is redirected to `localhost` on that same port: a port-forward to the
pod binds that port locally too, or the redirect reaches nothing. A client then
signs in once, and the pod's log gives the URL to follow.

**It has no probe.** The proxy opens a connection to Gmail for every connection
it accepts, a probe's included, and it exits when it cannot serve its
configuration. So its claim's drill reads the bytes alone, and does not start the
proxy on the restored copy (`kluster.components.apps.storage.backed`).

The image is the self-built `emailproxy` (`docker/emailproxy.Containerfile`),
pinned as `versions:image-emailproxy`, whose entrypoint reads the configuration
at `CONFIG` and keeps its cache at `CACHE`. Its image config names no user, so
the pod states a numeric one, `USER`, which owns the cache in its claim and
which the claim's movers run as.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Fronts, declared_constraints, expose
from kluster.components.apps.exposure import dialed_names
from kluster.components.apps.storage import Claim, SpotRestoreImages, backed, claim
from kluster.components.certificates import ISSUER
from kluster.conventions.routes import Exposure, Port
from kluster.lib import templates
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
    sealed_value,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'AUTHORIZATION_PORT',
    'CACHE',
    'CONFIG',
    'LABELS',
    'NAME',
    'NAMESPACE',
    'PORTED',
    'TLS',
    'TLS_SECRET',
    'USER',
    'EmailProxy',
)

#: The application's name: its Deployment.
NAME = 'emailproxy'

#: The legacy proxy's namespace, which the ported configuration is sealed to,
#: and a backed one of `conventions.backup`, whose writer key is sealed under
#: this name.
NAMESPACE = 'emailproxy'

#: The labels its pods carry and its raw port's Services select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The legacy Secret whose ciphertext is ported as it is: the mailbox's
#: address, and the OAuth client's identifier and secret. The program reads it
#: with `kluster.lib.k8s.sealed_ciphertext`.
PORTED = PortedSecret(name='emailproxy', namespace=NAMESPACE, keys=('account', 'client_id', 'client_secret'))

#: The configuration file and the token cache, where the image's entrypoint
#: names them.
CONFIG = '/config/emailproxy.config'
CACHE = '/data/credstore.config'

#: The directory the certificate's Secret is mounted at.
TLS = '/tls'

#: The Secret the certificate is issued into.
TLS_SECRET = 'emailproxy-tls'

#: The port the authorization page is served on in the pod, which the OAuth
#: client's redirect names on the loopback address.
AUTHORIZATION_PORT = 8080

#: The user and group the proxy runs as, which owns the cache in its claim. The
#: proxy writes nothing of its image's, so any user that is not root serves.
USER = 65532

#: The claim of the cache, in GiB, the least a claim takes: the cache runs to
#: kilobytes.
_CACHE_SIZE = 1

_TEMPLATE = 'templates/emailproxy.config.j2'

#: The proxy's resources: an estimate until its wave's soak reads it here
#: (cluster/migration.md §0 rule 7), which cites the legacy proxy for the shape
#: of its need. That proxy ran with no limit, on the homelab node throughout,
#: where `kube_pod_info` places it across the window, so its readings are its
#: own: a working set of 32.1 MiB on average and 58 MiB at its peak, and CPU
#: that stays near a millicore, 0.0031 cores at its highest five-minute rate,
#: in cores of the homelab's i9 (cluster/nodes.md §4.4). With no limit of its
#: own, what killed it for memory was the node's OOM killer, so the kill shows
#: the host's pressure, not the proxy's need. The memory request is what it
#: runs at, its mean working set rounded up, and the memory limit an estimate
#: above the peak (cluster/nodes.md §4.4); the CPU request is that section's
#: floor of 10m, above its 99th percentile of 1.2m. The CPU limit stands well
#: above the peak, since with no limit no throttled share shows a burst that a
#: five-minute rate averages away, such as the TLS handshakes of a client's
#: connection and of the proxy's own to Gmail.
_RESOURCES = Resources(
    Memory(request=40, limit=128),
    Cpu(request=10, limit=200),
    Legacy(
        declared='`emailproxy/emailproxy`: requests cpu 5m, memory 48Mi; no limits',
        working_set=58.0,
        cpu=0.0031,
        throttled=None,
        # At least one: kube-state-metrics reads `OOMKilled` as the
        # container's last terminated reason, a gauge that counts no kills.
        kills=1,
        node=LegacyNode.HOMELAB,
        window='the 56 days to 2026-12-12 05:45Z for the working set, the last 30 of them for CPU and kills',
        source="the legacy cluster's Prometheus, `mon/prometheus-prometheus`",
    ),
)


def _port(exposure: Exposure) -> Port:
    """The exposure's one row, a raw port on TCP, which IMAP is carried on."""
    if exposure.routes or len(exposure.ports) != 1:
        raise ValueError(
            f'emailproxy is reached at one raw port alone, and its exposure holds {len(exposure.ports)} raw ports '
            f'and {len(exposure.routes)} route rows'
        )
    (row,) = exposure.ports
    if row.transports is not conventions.Transports.TCP:
        raise ValueError(
            f'emailproxy serves IMAP over TCP alone, and its port {row.name!r} is on {row.transports.value}'
        )
    return row


def _certified(row: Port) -> tuple[str, ...]:
    """The names the certificate is issued for: each name the port is dialed at, refused where there is none."""
    names = dialed_names(row)
    if not names:
        raise ValueError(
            f'the port {row.name!r} is dialed at no name, and the certificate emailproxy serves on it names one'
        )
    return names


class EmailProxy(Component, pulumi_type='kluster:apps:EmailProxy'):
    """The proxy's namespace, its configuration, its certificate, its claim, its Deployment, and its raw port.

    `exposure` is its row of the census, one raw port; `image` is the pin it
    runs; `config` the ciphertext of each key of `PORTED`, as the program read
    it with `kluster.lib.k8s.sealed_ciphertext`; `writer_key` the namespace's
    sealed writer key as the program read it; `spot_restore` the images its
    claim's weekly drill runs; and `fronts` what
    the program read for `expose`. The providers arrive in `opts`: the
    Kubernetes provider for the cluster's objects and the Cloudflare one for
    its records.
    """

    namespace: ApplicationNamespace
    config: crds.bitnami.v1alpha1.SealedSecret
    certificate: crds.cert_manager.v1.Certificate
    cache: Claim
    deployment: k8s.apps.v1.Deployment

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        image: ImagePin,
        config: Ciphertext,
        writer_key: Ciphertext,
        spot_restore: SpotRestoreImages,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        row = _port(exposure)
        names = _certified(row)
        config_file = PurePosixPath(CONFIG)
        rendered = templates.render(
            __name__,
            _TEMPLATE,
            port=row.port,
            certificate=f'{TLS}/tls.crt',
            key=f'{TLS}/tls.key',
            authorization_port=AUTHORIZATION_PORT,
        )
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAMESPACE, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; the claim
        # and the sealed configuration take the plain name, and wait for the
        # namespace through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])

        self.config = sealed_value(
            f'{name}-config', PORTED, ciphertext=config, rendered={config_file.name: rendered}, opts=in_namespace
        )
        self.certificate = crds.cert_manager.v1.Certificate(
            f'{name}-certificate',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=namespace),
            spec=crds.cert_manager.v1.CertificateSpecArgs(
                dns_names=list(names),
                secret_name=TLS_SECRET,
                issuer_ref=crds.cert_manager.v1.CertificateSpecIssuerRefArgs(
                    name=ISSUER, kind='ClusterIssuer', group='cert-manager.io'
                ),
            ),
            opts=self.child_opts(),
        )
        self.cache = claim(
            f'{name}-cache',
            'cache',
            _CACHE_SIZE,
            backed(
                conventions.STANDARD,
                writer_key,
                databases=(),
                images=spot_restore,
                bytes_alone=(
                    'the proxy declares no probe, since it opens a connection to Gmail for every connection it '
                    'accepts, so its drill could read it ready only the moment it runs; the cache is one file '
                    'written whole, for which the bytes are all there is to prove'
                ),
            ),
            namespace=NAMESPACE,
            uid=USER,
            constraints=self.constraints,
            opts=in_namespace,
        )

        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pod when its configuration or its
                # certificate changes, a renewal included; the proxy reads
                # both only at its start.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                # The cache is one process's file, rewritten whole.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=self._pod(row, image=image, config_file=config_file),
            ),
            opts=self.child_opts(),
        )
        expose(
            name,
            exposure,
            namespace=namespace,
            backend=None,
            selector=LABELS,
            fronts=fronts,
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _pod(self, row: Port, *, image: ImagePin, config_file: PurePosixPath) -> k8s.core.v1.PodTemplateSpecArgs:
        cache_file = PurePosixPath(CACHE)
        return self.cache.pod(
            volume='cache',
            labels=LABELS,
            # It speaks IMAP to its clients and to Gmail alone, and never Kubernetes.
            automount_service_account_token=False,
            containers=[
                k8s.core.v1.ContainerArgs(
                    name=NAME,
                    image=str(image),
                    ports=[
                        k8s.core.v1.ContainerPortArgs(name='imap', container_port=row.port, protocol='TCP'),
                        k8s.core.v1.ContainerPortArgs(
                            name='authorization', container_port=AUTHORIZATION_PORT, protocol='TCP'
                        ),
                    ],
                    resources=_RESOURCES.requirements(),
                    security_context=restricted_container(),
                    volume_mounts=[
                        k8s.core.v1.VolumeMountArgs(name='config', mount_path=str(config_file.parent), read_only=True),
                        k8s.core.v1.VolumeMountArgs(name='cache', mount_path=str(cache_file.parent)),
                        k8s.core.v1.VolumeMountArgs(name='tls', mount_path=TLS, read_only=True),
                    ],
                )
            ],
            volumes=[
                # The rendered file alone: the sealed keys stay out of the
                # container's files.
                k8s.core.v1.VolumeArgs(
                    name='config',
                    secret=k8s.core.v1.SecretVolumeSourceArgs(
                        secret_name=PORTED.name,
                        items=[k8s.core.v1.KeyToPathArgs(key=config_file.name, path=config_file.name)],
                        # The file is the pod's group's to read alone.
                        default_mode=0o440,
                    ),
                ),
                self.cache,
                k8s.core.v1.VolumeArgs(
                    name='tls',
                    secret=k8s.core.v1.SecretVolumeSourceArgs(
                        secret_name=TLS_SECRET,
                        items=[k8s.core.v1.KeyToPathArgs(key=key, path=key) for key in ('tls.crt', 'tls.key')],
                        # The files are the pod's group's to read alone.
                        default_mode=0o440,
                    ),
                ),
            ],
        )
