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
configuration.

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
from kluster.components.apps.storage import Claim, backed, claim
from kluster.components.certificates import ISSUER
from kluster.conventions.routes import Exposure, Port
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Cpu,
    Measured,
    Memory,
    NodeClass,
    PortedSecret,
    Resources,
    Unprobed,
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

#: The claim of the cache, in GiB, which its node's pool reserves whole: the
#: least a claim takes. It holds one file, under 1 KiB: the account's access
#: and refresh tokens, encrypted, the salt and iteration count they are
#: encrypted under, when the access token expires and when the account was last
#: active. The proxy rewrites the file whole, so it grows with the length of
#: the tokens alone, and the rest is room to spare.
_CACHE_SIZE = 1

_TEMPLATE = 'templates/emailproxy.config.j2'

#: The proxy's resources. Its memory stands on Wave B's soak on this cluster,
#: a day on the worker under the 128Mi limit with no kill and no restart, its
#: working set peaking at a fifth of the limit. The memory request is its
#: anonymous memory, the mean of `container_memory_rss` over the same day in
#: this cluster's metrics store, 22.27 MiB, to the MiB above; the CPU request
#: is the 10m floor of cluster/nodes.md §4.4, above its 99th percentile of
#: 1.8m that day. No probe watches its start, so its limits answer to its
#: running reading alone; its start's peak, which the reading's note gives, is
#: half its memory limit.
#:
#: Its CPU limit stands on how many cores the proxy can use at once, read in
#: the pinned image, which runs emailproxy 2026.7.3 and cryptography 50.0.2 on
#: CPython 3.15.0, built with the interpreter's lock. The proxy is one process,
#: and starts no other as the image runs it, with `--no-gui` and
#: `--local-server-auth`. It serves each connection on one thread
#: (`emailproxy.py` L2456), which also signs that connection in. A login
#: derives the token cache's keys from the client's password, 1,200,000 and
#: 100,000 rounds of PBKDF2 (L648-649 and L677-680), and cryptography runs them
#: with the lock released (`src/rust/src/backend/kdf.rs` L57), as CPython does
#: TLS (`Modules/_ssl.c` L1098, L2831 and L2988). So one login uses one core
#: and no more, and logins that overlap use a core each.
_RESOURCES = Resources(
    Memory(request=23, limit=128),
    Cpu(
        request=10,
        limit=1000,
        reason=(
            'its reading was taken under a 200m limit, which throttled 36.08 % of its periods, and a 500m limit still '
            'throttled 7.66 %, 140 of the 1,827 it ran in from 2026-12-19 05:32Z to 2026-12-20 05:41Z. The kernel '
            'counts a 100 ms period as throttled where the container has spent its quota for it, 50 ms at 500m, and '
            'has work left. 1000m is a quota of 100 ms, all that one thread can run in a period, and a '
            "connection's work is one thread's, its login included, so no login needs more than this limit by itself. "
            'Logins that overlap can, while they overlap, since the key derivation that is most of a login runs on a '
            'core for each. For the CPU time spent under 500m, that is under 5 % of the periods even if every login '
            'overlapped another: work that spends a 100 ms quota spends at least two of 50 ms, so the 140 throttled '
            'periods of 1,827 become at most 70 of 1,757, 3.98 %. A limit above one core would shorten overlapping '
            "logins alone, and on a control plane it would take the core that 1000m leaves to etcd. The limit's own "
            'reading is still to be taken'
        ),
    ),
    Measured(
        working_set=24.25,
        memory_limit=128,
        cpu=0.0028,
        cpu_limit=200,
        throttled=36.08,
        kills=0,
        nodes=(NodeClass.WORKER,),
        window='2026-12-13 03:23Z to 2026-12-14 03:23Z',
        source="this cluster's history store, `vmsingle-history`, which the recent store matches",
        start=Unprobed(
            "the proxy opens a connection to Gmail for every connection it accepts, a probe's included, and exits "
            'when it cannot serve its configuration'
        ),
        note=(
            'over the 126 hours to 2026-12-18 08:00Z, which hold two of its pods, its working set peaked at 26.08 MiB '
            'and 36.46 % of its periods were throttled. Its start on the worker at 2026-12-19 03:36Z, three minutes '
            'after the worker booted, so the page cache held none of its binary, peaked at 63.23 MiB of '
            '`container_memory_max_usage_bytes` over its first ten minutes, and the kernel throttled 10 of its 30 '
            'periods. Under a 500m limit, from 2026-12-19 05:32Z to 2026-12-20 05:41Z, two of its pods on the worker ran '
            'in 1,827 periods and were throttled in 140, 7.66 %, and in 7.48 % without the first ten minutes of each. '
            'They spent 13.79 CPU-seconds in all, so no five minutes there averaged more than 0.046 cores'
        ),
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
    sealed writer key as the program read it; and `fronts` what the program
    read for `expose`. The providers arrive in `opts`: the Kubernetes provider
    for the cluster's objects and the Cloudflare one for its records.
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
            backed(conventions.STANDARD, writer_key),
            namespace=NAMESPACE,
            uid=USER,
            constraints=self.constraints,
            generation=1,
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
