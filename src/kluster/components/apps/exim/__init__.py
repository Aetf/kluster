"""The mail relay: exim, taking the cluster's mail and handing it to Gmail signed (rfc-008 §5.2).

The cluster's applications send their notifications through it: Authelia's
password resets and enrollments, and later immich's and Grafana's. A
sending component puts `conventions.MAIL_SENDER_LABEL` on its own pods, and
the pods carrying it are the only pods of another namespace that reach the
relay; exim itself relays for the cluster's pod ranges, in both
families, less its own pod's addresses, and for no other address. It relays
every message to Gmail's submission port under the relay's account. It serves
no certificate, so it offers no STARTTLS, and its senders speak to it in the
clear (`HOST`, `PORT`).

**The DKIM key is carried, not minted** (declarative/workloads.md §5). Every
mail zone publishes the public half under the selector `k8s`
(`conventions.DKIM_K8S`), so the relay signs with the private half the legacy
relay signs with, the sealed value `conventions.sealed.DKIM_EXIM`, mounted
where the configuration reads `tls.key`. Nothing here issues a key: a
certificate request would mint a fresh one that no zone publishes. Gmail
rewrites a From it does not recognize as the account or one of its send-as
aliases, and From is a signed header, so a sender sends as such an alias or
its signature fails all the same.

**The SMTP credential is ported as it is**: the legacy Secret's ciphertext,
sealed namespace-wide to `mail-system`, which the stack's configuration holds
under the legacy Secret's name (`SMTP`). That is why the namespace is the
legacy relay's, which the DKIM key's row names too.

The configuration is `templates/exim.conf.j2`, rendered with the pod ranges,
the primary zone, the smarthost and the DKIM selector and key path. Its pod is
held to amd64 nodes (`CONSTRAINTS`), since the pinned images are built for amd64
alone (rfc-008 §5.2), and holds no data: a queued message lives in the spool,
an `emptyDir`, until it is delivered, so whatever makes a new pod drops the
queue, a move of either image's pin included. The image's user is a name,
`exim`, so the pod states its number (rfc-008 §10.2); exim starts its daemon
for an administrative user alone, and that one is.

**The queue's length says whether mail is leaving**, and `exim_exporter`
beside exim serves it, as `exim_queue`: the message header files under the
spool's `input` directory, counted at each scrape. A message that is
delivered leaves the queue as it arrives, and one the smarthost defers, one
that cannot be signed and one that is frozen stay in it. `METRICS` scrapes
that series alone, and its alert, `MailQueueStuck`, fires once the queue has
held a message for two retry intervals on end, which operations.md §10.5
answers.

**The exporter reaches the spool, read-only, and the pod's network, and
nothing else of exim's.** The spool holds every message the relay carries,
its text included, from its arrival to its delivery. No network policy stands
between two containers of one pod, so exim itself refuses mail from its own
pod's addresses. The exporter runs as exim's user, which is who may read the
queue, and exim's environment holds the relay's app password. So the pod's
containers share no process namespace, in which one user's process reads the
environment of another of the same user, and none of the exporter's process
readings, its `exim_up` among them, says anything here. It counts a directory
it cannot read as an empty queue, so its path is written from the spool's own
mount path (`_INPUT`), and a queue held by hand is what shows the reading live
(operations.md §10.5). It shares exim's pod because the spool is that pod's
`emptyDir`. A pod is ready only while each of its containers is, so an
exporter that stops takes the relay's one endpoint away until the kubelet
has started it again.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps.metrics import Metrics, scraped
from kluster.components.monitoring.rules import COUNT, AlertRule
from kluster.conventions.alert import Citation, Tier
from kluster.lib import templates
from kluster.lib.k8s import (
    ApplicationNamespace,
    Ciphertext,
    Constraints,
    Cpu,
    Estimate,
    Measured,
    Memory,
    NodeClass,
    PortedSecret,
    Resources,
    Start,
    application_namespace,
    immutable_config_map,
    on_architecture,
    restricted_container,
    restricted_pod,
    sealed_value,
)
from kluster.lib.monitoring.jobs import bridged
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = (
    'CONFIGURATION',
    'CONSTRAINTS',
    'DKIM_SELECTOR',
    'EXIM_GROUP',
    'EXIM_USER',
    'HOST',
    'LABELS',
    'METRICS',
    'NAME',
    'NAMESPACE',
    'PORT',
    'RETRY_INTERVAL',
    'SERVICE',
    'SMTP',
    'Exim',
    'relay_configuration',
)

#: The application's name: its Deployment and its configuration.
NAME = 'exim'

#: The legacy relay's namespace, which the ported credential is sealed to and
#: the DKIM key's row names (declarative/workloads.md §5).
NAMESPACE = conventions.sealed.DKIM_EXIM.namespace

#: The labels its pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port the daemon listens on, which the Service forwards on unchanged.
#: Above 1024, so a user that is not root binds it with no capability.
PORT = 8025

#: The Service the cluster's senders name, and the name they reach it at.
SERVICE = 'smtp'
HOST = f'{SERVICE}.{NAMESPACE}.svc'

#: The user and group the image's packages create for exim, by number: an
#: administrative user, which is who exim starts its daemon for.
EXIM_USER = 100
EXIM_GROUP = 101

#: Where the relay hands every message: Gmail's submission port, in exim's
#: `host::port` form.
SMARTHOST = 'smtp.gmail.com::587'

#: The selector every mail zone publishes the relay's public key under, as
#: `<selector>._domainkey` (`components.dns.base`).
DKIM_SELECTOR = 'k8s'

#: Each data key of the ported credential, and the environment variable it
#: reaches exim under, which the configuration's authenticators read: the
#: relay's Gmail account, then its app password.
_SMTP_VARIABLES: Mapping[str, str] = {'smtp_user': 'SMTP_USERNAME', 'smtp_pass': 'SMTP_PASSWORD'}

#: The legacy Secret whose ciphertext is ported as it is: the program reads
#: it with `kluster.lib.k8s.sealed_ciphertext` (declarative/workloads.md §5).
SMTP = PortedSecret(name='exim', namespace=NAMESPACE, keys=tuple(_SMTP_VARIABLES))

#: Where the configuration is mounted: the path exim reads by default.
CONFIGURATION = '/etc/exim/exim.conf'

#: Where the DKIM key's Secret is mounted, and the file in it the
#: configuration names.
_DKIM_DIRECTORY = '/etc/exim/dkim'
(_DKIM_FILE,) = conventions.sealed.DKIM_EXIM.keys

#: The queue, which exim writes; the root filesystem is read-only.
_SPOOL = '/var/spool/exim'

#: The directory of the spool exim keeps each queued message's files in.
_INPUT = f'{_SPOOL}/input'

#: How often exim tries a deferred message again through its first two hours,
#: which the configuration's retry rule states. An attempt is made by a queue
#: run, which the image's command starts every 15 minutes.
RETRY_INTERVAL = dt.timedelta(minutes=15)

#: The exporter's port, its own default, apart from the one exim listens on.
_METRICS_PORT = 9636

#: Where the exporter looks for exim's log files: a directory of its own that
#: stays empty, since exim logs to the container's output.
_EXPORTER_LOGS = '/var/log/exim'

#: How long the queue holds a message before the alert fires: long enough for
#: a delivery that failed and a retry of it.
_STUCK = 2 * RETRY_INTERVAL

#: The queue's length, the scrape of it and the alert that reads it. The
#: length is read across a gap `ScrapeTargetDown` leaves unreported
#: (`bridged`), so a scrape that failed does not start the hold over. The two
#: intervals are a hold and not a window the length is read over, since a
#: window over a pod's first scrape holds one sample, which one message on its
#: way through would fill.
METRICS = Metrics(
    job=NAME,
    pods=LABELS,
    port=_METRICS_PORT,
    alerts=(
        AlertRule(
            alert='MailQueueStuck',
            expr=f'max({bridged(f'exim_queue{{job="{NAME}"}}')}) > 0',
            tier=Tier.ROUTINE,
            subject=None,
            title='邮件发不出去',
            meaning='邮件中转的队列里有邮件卡了半小时，系统发的邮件没有送到。',
            first_step='列出队列（exim -bp），看卡住的是哪封、为什么。',
            reading=f'队列里 {COUNT} 封',
            playbook=Citation('docs/operations.md', '10.5'),
            pending=_STUCK,
        ),
    ),
)

#: The file the configuration lands under in its ConfigMap.
_CONFIG_FILE = 'exim.conf'


def relay_configuration() -> str:
    """exim's configuration, rendered.

    It relays for the cluster's pod ranges, both families, less its own pod's
    addresses, and refuses every other client. It signs as the primary zone,
    which is the name it greets the smarthost with too, under `DKIM_SELECTOR`,
    with the key mounted from the sealed value.
    """
    return templates.render(
        'kluster.components.apps.exim',
        'templates/exim.conf.j2',
        domain=conventions.ZONE_PRIMARY,
        relay_from=(str(conventions.POD_CIDR_V4), str(conventions.POD_CIDR_V6)),
        port=PORT,
        smarthost=SMARTHOST,
        selector=DKIM_SELECTOR,
        dkim_key=f'{_DKIM_DIRECTORY}/{_DKIM_FILE}',
        account=_SMTP_VARIABLES['smtp_user'],
        password=_SMTP_VARIABLES['smtp_pass'],
        retry=conventions.duration(RETRY_INTERVAL),
    )


def _container(image: ImagePin, smtp_secret: pulumi.Input[str]) -> k8s.core.v1.ContainerArgs:
    # Probed at the port: a connection is accepted once the daemon listens.
    probe = k8s.core.v1.ProbeArgs(tcp_socket=k8s.core.v1.TCPSocketActionArgs(port='smtp'), period_seconds=10)
    return k8s.core.v1.ContainerArgs(
        name=NAME,
        image=str(image),
        ports=[k8s.core.v1.ContainerPortArgs(name='smtp', container_port=PORT, protocol='TCP')],
        env=[
            k8s.core.v1.EnvVarArgs(
                name=variable,
                value_from=k8s.core.v1.EnvVarSourceArgs(
                    secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=smtp_secret, key=key)
                ),
            )
            for key, variable in _SMTP_VARIABLES.items()
        ],
        readiness_probe=probe,
        # exim forks a process per connection, and the spool's page cache
        # counts against the memory limit, so the limit is sized for a handful
        # of concurrent deliveries; a cap of a few millicores delays its
        # greeting past a client's connect timeout.
        resources=Resources(
            Memory(request=32, limit=64),
            Cpu(request=5, limit=500),
            Measured(
                working_set=1.7,
                memory_limit=64,
                cpu=0.0003,
                cpu_limit=500,
                throttled=0,
                kills=0,
                nodes=(NodeClass.WORKER,),
                window='2026-12-03 21:42Z to 2026-12-05 00:59Z',
                source="this cluster's metrics store, `vmsingle-monitoring-victoria-metrics-k8s-stack`",
                start=Start.bounded(
                    binary=5.3,
                    heap=0.6,
                    cpu_limit=500,
                    seconds=0,
                    nodes=(NodeClass.WORKER,),
                    window=600,
                    source='the start on the worker at 2026-12-07 05:17Z; its binary exim and the libraries it links',
                ),
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='config', mount_path=CONFIGURATION, sub_path=_CONFIG_FILE, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='dkim', mount_path=_DKIM_DIRECTORY, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='spool', mount_path=_SPOOL),
        ],
    )


def _exporter(image: ImagePin) -> k8s.core.v1.ContainerArgs:
    return k8s.core.v1.ContainerArgs(
        name='exporter',
        image=str(image),
        args=[
            f'--exim.input-path={_INPUT}',
            f'--exim.log-path={_EXPORTER_LOGS}',
            f'--web.listen-address=:{METRICS.port}',
            f'--web.telemetry-path={METRICS.path}',
        ],
        ports=[METRICS.container_port()],
        resources=Resources(
            Memory(request=24, limit=64),
            Cpu(request=1, limit=100),
            Estimate(
                'the exporter has run on neither cluster. The pinned image, run over a spool the pinned exim wrote, '
                'peaked at about 24 MB, half of it the page cache of its binary, and a scrape took about a '
                'millisecond of CPU'
            ),
        ).requirements(),
        security_context=restricted_container(),
        volume_mounts=[
            k8s.core.v1.VolumeMountArgs(name='spool', mount_path=_SPOOL, read_only=True),
            k8s.core.v1.VolumeMountArgs(name='exporter-logs', mount_path=_EXPORTER_LOGS),
        ],
    )


#: What the relay's pod states: amd64 nodes alone, since its pinned images,
#: exim's and the exporter's, are built for amd64 alone and the scheduler does
#: not read an image's platforms.
CONSTRAINTS: Constraints = on_architecture('amd64', 'runs images built for amd64 alone (rfc-008 §5.2)')


class Exim(Component, pulumi_type='kluster:apps:Exim'):
    """The mail relay, who may send through it, and its queue's scrape.

    It declares the relay's namespace, its two Secrets, its configuration, its
    Deployment and its Service. `image` is the pin it runs; `exporter` the pin
    its queue's exporter runs; `smtp` and `dkim` are the ciphertexts
    `kluster.lib.k8s.sealed_ciphertext` reads for the ported credential,
    `SMTP`, and for the DKIM key, `conventions.sealed.DKIM_EXIM`. Who may
    send is the pods carrying `conventions.MAIL_SENDER_LABEL`, which each
    sending component puts on its own. The Kubernetes provider arrives in
    `opts`. It has no exposure: its senders are in the cluster.
    """

    namespace: ApplicationNamespace
    smtp: crds.bitnami.v1alpha1.SealedSecret
    dkim: crds.bitnami.v1alpha1.SealedSecret
    config: k8s.core.v1.ConfigMap
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service
    senders: crds.cilium.v2.CiliumNetworkPolicy

    def __init__(
        self,
        name: str,
        *,
        image: ImagePin,
        exporter: ImagePin,
        smtp: Ciphertext,
        dkim: Ciphertext,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        self.constraints = CONSTRAINTS
        self.namespace = application_namespace(f'{name}-namespace', name=NAMESPACE, opts=self.child_opts())
        # Read off the namespace, so each object in it waits for it.
        namespace = self.namespace.namespace.metadata.name

        # Each value names its namespace, so its object waits for it here.
        behind = self.child_opts(depends_on=[self.namespace.namespace])
        self.smtp = sealed_value(f'{name}-smtp', SMTP, ciphertext=smtp, opts=behind)
        self.dkim = sealed_value(f'{name}-dkim', conventions.sealed.DKIM_EXIM, ciphertext=dkim, opts=behind)
        # exim reads its configuration at its start.
        self.config = immutable_config_map(
            name, namespace=namespace, data={_CONFIG_FILE: relay_configuration()}, opts=self.child_opts()
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=namespace,
                # Reloader rolls the pods when the sealing controller updates a
                # Secret they read; exim reads them only at its start.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(LABELS)),
                    spec=k8s.core.v1.PodSpecArgs(
                        # It speaks SMTP alone, and never Kubernetes.
                        automount_service_account_token=False,
                        **self.constraints.pod_fields(),
                        # The exporter would read the app password in exim's
                        # environment through a shared one.
                        share_process_namespace=False,
                        # The DKIM key's file is the group's to read alone.
                        security_context=restricted_pod(EXIM_USER, group=EXIM_GROUP, fs_group=EXIM_GROUP),
                        containers=[_container(image, self.smtp.metadata.name), _exporter(exporter)],
                        volumes=[
                            k8s.core.v1.VolumeArgs(
                                name='config',
                                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=self.config.metadata.name),
                            ),
                            k8s.core.v1.VolumeArgs(
                                name='dkim',
                                secret=k8s.core.v1.SecretVolumeSourceArgs(
                                    secret_name=conventions.sealed.DKIM_EXIM.name, default_mode=0o440
                                ),
                            ),
                            k8s.core.v1.VolumeArgs(name='spool', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs()),
                            k8s.core.v1.VolumeArgs(
                                name='exporter-logs', empty_dir=k8s.core.v1.EmptyDirVolumeSourceArgs()
                            ),
                        ],
                    ),
                ),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=SERVICE, namespace=namespace),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='smtp', port=PORT, target_port='smtp', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )
        self.senders = _senders(name, namespace=namespace, opts=self.child_opts())
        scraped(f'{name}-metrics', METRICS, namespace=namespace, opts=self.child_opts())

        self.register_outputs({})


def _senders(
    name: str, *, namespace: pulumi.Input[str], opts: pulumi.ResourceOptions
) -> crds.cilium.v2.CiliumNetworkPolicy:
    """The policy admitting the pods carrying `conventions.MAIL_SENDER_LABEL`, from any namespace, to SMTP alone.

    The namespace's default-deny admits no other namespace's pods. A peer
    selector that names no namespace selects in the policy's own, so the
    peer asks for the namespace label to exist, which selects in every
    namespace
    ([`kubernetes.rst` L216-219](https://github.com/cilium/cilium/blob/v1.20.1/Documentation/security/policy/kubernetes.rst#L216-L219)).
    exim relays for any other pod's address of the pod ranges; this is what
    keeps a pod that is not a sender from sending as the relay's account.
    """
    return crds.cilium.v2.CiliumNetworkPolicy(
        f'{name}-senders',
        metadata=k8s.meta.v1.ObjectMetaArgs(name='senders', namespace=namespace),
        spec=crds.cilium.v2.CiliumNetworkPolicySpecArgs(
            description="Admit the pods labelled as mail senders, from any namespace, to the relay's SMTP port alone.",
            endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecEndpointSelectorArgs(match_labels=dict(LABELS)),
            ingress=[
                crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(
                    from_endpoints=[
                        crds.cilium.v2.CiliumNetworkPolicySpecIngressFromEndpointsArgs(
                            match_labels=dict(conventions.MAIL_SENDER_LABEL),
                            match_expressions=[
                                crds.cilium.v2.CiliumNetworkPolicySpecIngressFromEndpointsMatchExpressionsArgs(
                                    key='k8s:io.kubernetes.pod.namespace', operator='Exists'
                                )
                            ],
                        )
                    ],
                    to_ports=[
                        crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsArgs(
                            ports=[
                                crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsPortsArgs(
                                    port=str(PORT), protocol='TCP'
                                )
                            ]
                        )
                    ],
                )
            ],
        ),
        opts=opts,
    )
