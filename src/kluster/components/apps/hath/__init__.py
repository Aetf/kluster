"""hath, the Hentai@Home client (rfc-008 §5.4).

The client serves a slice of the H@H network's archive from its cache, and
takes commands from the network over the same port. **It is reached and
leaves at one address**: the network takes the address the client's calls
arrive from as the client's identity and tests the client's port there, so the
port is the census's one raw port on TCP at the `Dedicated` front, which is
the dedicated node's own address. How the client leaves is the node's:
rfc-008 §5.4 puts the reserved address on that node's primary private address,
so every pod on the node leaves through it by the node's own masquerading, and
nothing here declares egress.

**Its cache holds it to that node.** The cache and the client's state beside it
are one claim of the node volume `CACHE_VOLUME`'s class
(`conventions.node_volume_class`), whose allowed topology is the label of the
node carrying the volume, so the scheduler places the client there and the pod
selects no node. The volume's row follows the dedicated VIP
(`conventions.FOLLOWS_DEDICATED_VIP`), so the node that holds the cache is the
node that holds the address; a row that does not follow it is refused, since
the client would be reached at one node and run on another. The client's
port is answered on its own node, and the proxy replacement translates a
connection to a local backend without rewriting its source (Cilium's
`kubeproxy-free.rst`, "Direct Server Return (DSR)"), so the client sees each
caller's address and keeps the network's origin check on its commands.

**The cache is preserved, and nothing backs it up**: a slice of a distributed
archive whose redundancy is the network it came from, so the claim takes `off`
and is protected, and the class retains its data (cluster/storage.md §3.3;
declarative/workloads.md §2). The claim is mounted a directory at a time at
each directory the client's start script names, `DIRECTORIES`, which are the
image's volumes too: a volume of the image that no mount covers would hide
what the claim holds there.

**Its login is the ported Secret's**, `PORTED`: the legacy ciphertext, sealed
namespace-wide to the legacy client's namespace, which is why the namespace is
that one (declarative/workloads.md §5). It is mounted as the one file
`LOGIN`, which the start script writes only where it is absent and the client
reads at its start, so Reloader rolls the pod when the Secret changes.

**One client at a time.** The network refuses two clients online under one
login, so a rollout stops the old pod before it starts the new one. The start
script `exec`s the client, so the kubelet's stop reaches its shutdown hook,
which signs off at the network and lets the requests in flight finish, about
30 seconds by the client's own account; five minutes bounds it.

**The migration's layer is the stage, the legacy cache, and its seed**, all
deleted at the cut (rfc-008 §5.4). The legacy client's cache is a read-only
`nas_claim` of `LEGACY`, and the cache's claim is seeded from it
(`kluster.components.apps.storage.Seeding`) by one pass at a time, the
stage's tag (`Stage`). A pass that is not final is the warm copy, which runs
while the legacy client serves and which the apply does not wait for, so the
client stays at zero. The final pass is taken once the legacy client is gone:
the apply waits for it, and the client, scaled to one, is ordered after it, so
it never starts on a cache the pass has not finished writing; the client is
ordered after the seed's source in every stage. Nothing but the seed's source
mounts the NAS claim, so the client's pod states no home site.

**It has no probe.** The network tests the port as soon as the client tells it
the client is up, and an endpoint a readiness probe held back for its period
would fail that test.

**A closed binary serves the public here, beside etcd**, so it runs under the
namespace's `restricted` level, with a CPU limit and a read-only root
filesystem (cluster/architecture.md, workload-origin risk). The image is
`frosty5689/hath`, pinned as `versions:image-hath`. Its image config names no
user, so the pod states one, `USER`, which owns what the client writes in its
claim and which any mover of the claim runs as.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps import Fronts, declared_constraints, expose
from kluster.components.apps.storage import Claim, NasClaim, Seeding, claim, nas_claim, off
from kluster.conventions.routes import Dedicated, Exposure, Port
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
    'CACHE_VOLUME',
    'DIRECTORIES',
    'LABELS',
    'LEGACY',
    'LOGIN',
    'NAME',
    'NAMESPACE',
    'PORTED',
    'ROOT',
    'USER',
    'Hath',
    'Stage',
)

#: The application's name: its Deployment.
NAME = 'hath'

#: The legacy client's namespace, which the ported login is sealed to.
NAMESPACE = 'hath'

#: The labels its pods carry, which its raw port's Services and allow select.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The row of `conventions.NODE_VOLUMES` whose class the cache is claimed under.
CACHE_VOLUME = 'hath-cache'

#: The legacy client's directory on the NAS, under the export: its cache and
#: state, which the seed copies to the root of the cache's claim. The stage's
#: head reads its root as holding `DIRECTORIES` (rfc-008 §10.3, slice 33).
LEGACY = 'Hath'

#: The legacy Secret whose ciphertext is ported as it is: the client's ID and
#: key, as the one line the client reads. The program reads it with
#: `kluster.lib.k8s.sealed_ciphertext`.
PORTED = PortedSecret(name='hath', namespace=NAMESPACE, keys=('client_login',))

#: The directory the image's start script names every directory of the client
#: under.
ROOT = '/hath'

#: The directories the start script hands the client, each a volume of the
#: image, and each a directory of the claim: the cache, the client's state, its
#: downloads, its log and its scratch.
DIRECTORIES = ('cache', 'data', 'download', 'log', 'tmp')

#: The login file the client reads, in its state directory.
LOGIN = f'{ROOT}/data/client_login'

#: The user and group the client runs as, which owns the claim's files.
USER = 1000

#: The cache's claim, in GiB: 49.3 GiB of data, on a volume that keeps a few
#: GiB beside it (rfc-008 §4.2). `local-path` enforces no size; how much the
#: client caches is its setting at the network.
_CACHE_GIB = 50

#: How long the client is given to stop: it signs off at the network, which
#: otherwise counts it as gone uncleanly, in about 30 seconds by its own
#: account, and this bounds it.
_GRACE_SECONDS = 300


@dataclass(frozen=True)
class Stage:
    """The migration's layer (rfc-008 §5.4), deleted at the cut: the seed's pass, and whether it is the final one.

    `tag` names the pass, a tag the pair has not recorded, set for a final
    pass only while the pass before it is idle (storage.md §3.1). `final`
    says the legacy client is gone, so the pass is waited for and the client
    starts behind it. Waiting and starting are one field: a client started
    beside a pass nobody waits for would run while its cache is written.
    """

    tag: str
    final: bool


def _port(exposure: Exposure) -> Port:
    """The exposure's one row: a raw port on TCP at the `Dedicated` front, refused otherwise."""
    if exposure.routes or len(exposure.ports) != 1:
        raise ValueError(
            f'hath is reached at one raw port alone, and its exposure holds {len(exposure.ports)} raw ports '
            f'and {len(exposure.routes)} route rows'
        )
    (row,) = exposure.ports
    if row.transports is not conventions.Transports.TCP:
        raise ValueError(f'hath serves over TCP alone, and its port {row.name!r} is on {row.transports.value}')
    if not isinstance(row.internet, Dedicated):
        raise ValueError(
            f"the network tests hath's port at the address its calls leave from, which is the dedicated node's own, "
            f'and the port {row.name!r} is at {type(row.internet).__name__} on `internet`'
        )
    return row


def _cache_class() -> str:
    """The class of the cache's node volume, refused unless the volume is on the node that holds the dedicated address."""
    entry = conventions.NODE_VOLUMES.get(CACHE_VOLUME)
    if entry is not None and entry.node is not conventions.FOLLOWS_DEDICATED_VIP:
        raise ValueError(
            f'the node volume {CACHE_VOLUME!r} is attached to {entry.node!r}, and the client it holds there is '
            "reached at the dedicated node's address: the volume must follow the dedicated VIP (`FOLLOWS_DEDICATED_VIP`)"
        )
    return conventions.node_volume_class(CACHE_VOLUME)


class Hath(Component, pulumi_type='kluster:apps:Hath'):
    """The client's namespace, its login, its cache's claim seeded from the legacy cache, its Deployment, and its raw port.

    `exposure` is its row of the census, one raw port at the `Dedicated`
    front; `image` is the pin it runs; `login` the ciphertext of each key of
    `PORTED`, as the program read it with
    `kluster.lib.k8s.sealed_ciphertext`; `stage` the seed's pass, the
    migration's layer, and whether the client runs behind it; and `fronts`
    what the program read for `expose`. The providers arrive in
    `opts`: the Kubernetes provider for the cluster's objects and the
    Cloudflare one for its records.
    """

    namespace: ApplicationNamespace
    login: crds.bitnami.v1alpha1.SealedSecret
    legacy: NasClaim
    cache: Claim
    deployment: k8s.apps.v1.Deployment

    def __init__(
        self,
        name: str,
        *,
        exposure: Exposure,
        image: ImagePin,
        login: Ciphertext,
        stage: Stage,
        fronts: Fronts,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        row = _port(exposure)
        cache_class = _cache_class()
        super().__init__(name, opts=opts)

        self.namespace = application_namespace(f'{name}-namespace', name=NAMESPACE, opts=self.child_opts())
        self.constraints = declared_constraints(exposure, self.namespace)
        # Read off the namespace, so each object in it waits for it; the claim
        # and the sealed login take the plain name, and wait for the namespace
        # through opts.
        namespace = self.namespace.namespace.metadata.name
        in_namespace = self.child_opts(depends_on=[self.namespace.namespace])

        self.login = sealed_value(f'{name}-login', PORTED, ciphertext=login, opts=in_namespace)
        self.legacy = nas_claim(
            f'{name}-legacy', 'legacy', LEGACY, namespace=NAMESPACE, read_only=True, opts=in_namespace
        )
        self.cache = claim(
            f'{name}-cache',
            'cache',
            _CACHE_GIB,
            off("a slice of the H@H network's archive, whose redundancy is the network it came from"),
            namespace=NAMESPACE,
            uid=USER,
            constraints=self.constraints,
            seeded_from=Seeding(self.legacy, stage.tag, waited=stage.final),
            storage_class=cache_class,
            protect=True,
            opts=in_namespace,
        )
        # `claim` returns a seed wherever it is handed `seeded_from`.
        seed = self.cache.seed

        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pod when the login changes: the client
                # reads it at its start alone.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1 if stage.final else 0,
                # Two clients online under one login are refused by the network.
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(
                        labels=dict(LABELS), annotations=dict(self.cache.pod_annotations)
                    ),
                    spec=self._pod(row, image=image),
                ),
            ),
            # The client is ordered after the seed's source. Under a final pass
            # the source's update is the wait for that pass, so the client's
            # update is issued after it, and a pass that fails or times out
            # leaves the client where it was.
            opts=self.child_opts(depends_on=[seed.source] if seed is not None else None),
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

    def _pod(self, row: Port, *, image: ImagePin) -> k8s.core.v1.PodSpecArgs:
        return k8s.core.v1.PodSpecArgs(
            # It speaks to the network and its clients alone, and never to
            # Kubernetes.
            automount_service_account_token=False,
            **self.cache.constraints.pod_fields(),
            termination_grace_period_seconds=_GRACE_SECONDS,
            # The login's file is the group's to read alone, and the claim's
            # root opens to the group alone.
            security_context=restricted_pod(USER, fs_group=USER),
            containers=[
                k8s.core.v1.ContainerArgs(
                    name=NAME,
                    image=str(image),
                    # The image's start script hands the client every directory
                    # and appends this to its arguments: the port it listens on,
                    # which its Services forward to unchanged.
                    env=[k8s.core.v1.EnvVarArgs(name='EXTRA_ARGS', value=f'--port={row.port}')],
                    ports=[k8s.core.v1.ContainerPortArgs(name=row.name, container_port=row.port, protocol='TCP')],
                    # An estimate, which the soak's end replaces with a
                    # reading on a control plane (cluster/migration.md §0 rule
                    # 7): the client's cache holds it to the node of the
                    # dedicated address, a control plane, two A1 cores
                    # (cluster/nodes.md §1.1). The legacy client ran into both
                    # of its limits: its CPU came in bursts the limit cut,
                    # throttled in every week of the window, and its working
                    # set rose to its memory limit. So its peaks show where
                    # those limits stood, not what it needs
                    # (declarative/workloads.md §1), and both limits go above
                    # them. The CPU limit holds a closed binary that serves
                    # the public beside etcd to one core's time of the node's
                    # two while the node has CPU to spare. Under contention
                    # what etcd and the API server keep is the control
                    # plane's reservation, by weight, whatever this limit is,
                    # and the client's share there follows its request
                    # (cluster/nodes.md §1.1). The requests are what the
                    # legacy client ran at (cluster/nodes.md §1.1), sized as
                    # §4.4 sizes a request: its 99th-percentile CPU, in cores
                    # of the homelab's i9, which are no cores of A1, and its
                    # mean working set.
                    resources=Resources(
                        Memory(request=320, limit=768),
                        Cpu(request=65, limit=1000),
                        Legacy(
                            declared='`hath/hath`: requests cpu 20m, memory 196Mi; limits cpu 200m, memory 512Mi',
                            working_set=512.0,
                            cpu=0.1997,
                            throttled=49.0,
                            # At least one: kube-state-metrics reads
                            # `OOMKilled` as one pod's last terminated reason,
                            # and the OOM events cAdvisor counts read 0.
                            kills=1,
                            node=LegacyNode.HOMELAB,
                            window='the 55 days to 2026-12-11, the retention of its store',
                            source="the legacy cluster's Prometheus, `mon/prometheus-prometheus`",
                        ),
                    ).requirements(),
                    security_context=restricted_container(),
                    volume_mounts=[
                        *(
                            k8s.core.v1.VolumeMountArgs(name='cache', mount_path=f'{ROOT}/{it}', sub_path=it)
                            for it in DIRECTORIES
                        ),
                        k8s.core.v1.VolumeMountArgs(
                            name='login', mount_path=LOGIN, sub_path=PORTED.keys[0], read_only=True
                        ),
                    ],
                )
            ],
            volumes=[
                k8s.core.v1.VolumeArgs(
                    name='cache',
                    persistent_volume_claim=k8s.core.v1.PersistentVolumeClaimVolumeSourceArgs(
                        claim_name=self.cache.claim.metadata.name
                    ),
                ),
                k8s.core.v1.VolumeArgs(
                    name='login',
                    secret=k8s.core.v1.SecretVolumeSourceArgs(secret_name=PORTED.name, default_mode=0o440),
                ),
            ],
        )
