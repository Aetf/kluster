"""The `k8s-base` stack: everything cluster-scoped that speaks the k8s API.

Gateway API CRDs, Cilium, sealed-secrets, cert-manager, CNPG and VolSync with
the volume snapshot definitions it watches and the snapshot controller,
TopoLVM with the StorageClasses it serves, VictoriaMetrics, NFD and the GPU plugin, the small standing set the legacy
cluster proved, the hourly etcd snapshot with its daily restore-verify, the
state table's daily upkeep, the `PriorityClass` a held pod runs at, the
patches that put a replica of the cluster's DNS on each site and the
controller of GitHub's runner scale sets — in the
dependency order
docs/declarative/cluster-infra.md §1 states. The component list is closed:
additions argue for themselves in writing first.

Its components live in areas of `kluster/components/`, the way `physical`
composes the areas it declares: this module stays the wiring, a component for
each thing the closed list installs -- an entry is one component, or one per
part where its parts are installed separately -- each handed what it is
installed behind; those edges are the dependency chain that lets one `up`
converge from an empty cluster. Cilium's BGP session is such a part: its
password is a sealed value and the sealing controller is installed behind
Cilium. The node check `internet-gw` answers is another:
its responder is a held pod, and the class it runs at is installed behind
Cilium. What every component shares — installing a pinned chart,
creating a namespace at its Pod Security level, sealing a secret, labeling a
Service into a load-balancer pool — is in `kluster.lib.k8s`.

Beside the pins, the program reads what follows. The cluster-admin kubeconfig
opens the one Kubernetes provider every component is declared through, and is
a config secret of this stack's own (rfc-007 §3.1). The `physical` stack
generates it, and it cannot cross the stack boundary by StackReference, the way
the machine facts do (declarative/README.md §2): `physical` is encrypted under
a passphrase of its own (rfc-005 §5.1), and a StackReference elides the secrets
the reading stack cannot decrypt. So `credentials derived sync --only
kubeconfig` copies it out of `physical`'s state into this stack's
configuration, and it is read so that anything but a kubeconfig stops the run
(`kluster.lib.k8s.kubeconfig_from`). The expiry of the client certificate it
carries is read off it too, and a kubeconfig that authenticates any other
way is refused (`kluster.lib.k8s.client_certificate_expiry`): monitoring
alerts ahead of that date, after which the copy no longer opens the cluster
(operations.md §2.5). Beside it is the random provider, which
reads nothing and generates what a component keeps in state, such as Grafana's
admin password. The monitoring component is handed Grafana's roll of route
rows, the census's exposure of Grafana's application (`conventions.sso.GRAFANA_APPLICATION`),
and its client with the ciphertext of the client's values
(`GRAFANA_ROUTES`, `GRAFANA_SSO_CLIENT`). Where the roll
publishes a name, its records are declared through a Cloudflare provider
opened with the zones token and in the zones the `dns` stack identifies, read
across a StackReference, as `apps` declares its own; a roll that publishes
none builds no provider and reads neither. Grafana's client's values are read
only where it is handed a client. The addresses the `internet` pool is made of
are plain machine facts, and they do cross by StackReference: the cloud nodes'
private IPv4s and GUAs and the balancer's two public ones (rfc-007 §4.4,
`kluster.components.cilium.internet_pool_members`), each read so that anything
but an address stops the run (`kluster.lib.stack_addresses`). The worker's
static IPv4 (`HOMELAB_NODE_IPV4`) is a convention, and its live IPv6 GUA and
home delegated-prefix egress deny are reconciled in-cluster by
`WorkerGuaSync`. The OCIDs of the cloud nodes' volumes and of
their primary VNICs cross the same way, which the pull of OCI's volume and
VNIC series names its series by; they are read so that anything but a map of
OCIDs stops the run (`kluster.lib.stack_volumes`, `kluster.lib.stack_vnics`). The age recipients the etcd snapshots are
encrypted to are the backup window's, read from the committed file as the
state backend's dumps are (`kluster.lib.state_backend.committed.window_recipients`),
and after them the restore-verify's committed recipient
(`kluster.lib.etcd_backup`), each read so that a line that is no recipient,
or a file that is absent, stops the run, as does a file that names a
generation outside the window or lacks the current one. And the sealed values
it declares are plain values of this stack's configuration, under the one key
`conventions.sealed.CONFIG_KEY`, read out per value by the value's census row
(`kluster.lib.k8s.sealed_ciphertext`) and handed to the component that
declares it (rfc-007 §6.2). One the stack does not hold stops the run,
naming the value and the command that seals it.

The chart set is pinned on first contact (declarative/README.md, "Deliberately
not pre-decided"), and each chart is a `versions:chart-<name>` pin in
`versions/k8s-base.yaml`, which renovate moves (framework/pulumi.md §3.2), as
the Gateway API definitions are a `versions:manifest-<name>` pin and the images a component runs beside a chart,
the snapshot controller's, TopoLVM's, the monitoring stack's history store, log store,
log agents, backups, restores, OCI pull, issue receiver and its commenter, the etcd snapshot, its restore-verify, the state
table's upkeep and the node check's responder, `versions:image-<name>` pins; a component installs what the program reads
through `kluster.lib.versions` and hands it. The volume snapshot definitions are
a file of this repository, at the release of the snapshot controller's image
(`kluster.lib.snapshot_definitions`). The custom resources are written
against `sdks/crds`, which `mise x -- uv run update_crds` regenerates from the
same pins, but for the VictoriaMetrics operator's, whose classes the type check
cannot afford yet (`kluster.components.monitoring.operator_objects`).
"""

from __future__ import annotations

import asyncio

import pulumi
import pulumi_cloudflare as cloudflare
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.components.actions_runners import RunnerController
from kluster.components.apps.exposure import Fronts
from kluster.components.backup.etcd import EtcdRestoreVerify, EtcdSnapshots
from kluster.components.backup.snapshots import SnapshotController, SnapshotDefinitions
from kluster.components.backup.volsync import VolSync
from kluster.components.certificates import CertManager
from kluster.components.cilium import (
    BgpSession,
    Cilium,
    InternetPoolMembers,
    NodeCheck,
    WorkerGuaSync,
    internet_pool_members,
)
from kluster.components.coredns import CoreDnsPerSite
from kluster.components.gpu import IntelGpuPlugin, NodeFeatureDiscovery
from kluster.components.monitoring import Monitoring, grafana
from kluster.components.postgres import PostgresOperator
from kluster.components.reloader import Reloader
from kluster.components.scheduling import HeldPriority
from kluster.components.sealing import SealedSecretsController
from kluster.components.state_upkeep import StateUpkeep
from kluster.components.topolvm import TopoLvm
from kluster.lib import etcd_backup, stack_vnics, stack_volumes, stacks
from kluster.lib.k8s import KUBECONFIG_KEY, client_certificate_expiry, kubeconfig_from, sealed_ciphertext
from kluster.lib.monitoring.vmsingle import STACK_CHART, STACK_RELEASE
from kluster.lib.release_assets import fetch_manifest
from kluster.lib.snapshot_definitions import snapshot_definitions
from kluster.lib.state_backend import committed
from kluster.lib.versions import versions


def _roll(exposure: conventions.routes.Exposure) -> tuple[grafana.GrafanaRoute, ...]:
    """The exposure's route rows as Grafana's roll; refused for any row Grafana cannot answer at, a raw port and a device included."""
    if exposure.ports or exposure.device is not None:
        raise ValueError(f"{conventions.sso.GRAFANA_APPLICATION}: Grafana's exposure is routes by name alone")
    roll: list[grafana.GrafanaRoute] = []
    for row in exposure.routes:
        match row:
            case conventions.routes.Route():
                roll.append(row)
            case conventions.routes.Held(row=conventions.routes.Route() as held):
                roll.append(conventions.routes.Held(held))
            case _:
                raise ValueError(
                    f"{conventions.sso.GRAFANA_APPLICATION}: Grafana's exposure holds {row}, which is no route by name"
                )
    return tuple(roll)


#: Grafana's roll of route rows, which the monitoring component declares
#: Grafana's routes from, and its client of `conventions.sso.CLIENTS`, which
#: it signs in through the portal with: its application's exposure, and its
#: client's row (rfc-008 §5.5).
GRAFANA_ROUTES: tuple[grafana.GrafanaRoute, ...] = _roll(
    conventions.routes.EXPOSURES[conventions.sso.GRAFANA_APPLICATION]
)
GRAFANA_SSO_CLIENT: conventions.sso.Client | None = conventions.sso.client_of(conventions.sso.GRAFANA_APPLICATION)


async def main() -> None:
    config = pulumi.Config()

    # Fetched before anything is declared: it reads no output, and is refused
    # unless its bytes are the pin's.
    gateway_api_definitions = await asyncio.to_thread(fetch_manifest, versions.manifest['gateway-api'])

    # Read so that anything but a kubeconfig stops the run, naming what it
    # found: no copy in this stack's configuration, or one that is blank or
    # the unknown sentinel a targeted apply exports. The provider would read
    # each as an unreachable cluster -- plain resources previewing green by
    # echoing their inputs -- or, handed nothing, fall back to the shell's
    # `$KUBECONFIG`.
    kubeconfig = kubeconfig_from(config.get_secret(KUBECONFIG_KEY))
    # The identifier says which cluster this is, so a kubeconfig that names a
    # moved address (operations.md §3.9) names the same one, and the provider is
    # updated. Without it `pulumi-kubernetes` takes another server or another
    # authority in the kubeconfig for another cluster, and replaces the provider
    # with every object it holds (`DiffConfig` in
    # `provider/pkg/provider/provider.go` at v4.35.2). What it gives up is that
    # a kubeconfig of another cluster is an update as well: the state then says
    # that cluster holds every object, until a refresh reads that it does not.
    # A rebuild refreshes this stack and `apps` before it applies either
    # (operations.md §3.5). The state holds the identifier, and another value
    # replaces the provider and every object, the server being the same or not:
    # a rename of `CLUSTER_NAME` does that.
    provider = k8s.Provider(
        f'{conventions.CLUSTER_NAME}-kubernetes',
        kubeconfig=kubeconfig,
        cluster_identifier=conventions.CLUSTER_NAME,
    )
    # When the copy's client certificate expires, which `KubeconfigCopyExpiring`
    # is built from. Declassified: a certificate's `NotAfter` is in its public
    # half, and the date in the rule is the one trace of the copy a preview can
    # show, moving a year on when a sync's pull request carries a new one.
    kubeconfig_expiry = pulumi.Output.unsecret(kubeconfig.apply(client_certificate_expiry))
    physical = stacks.reference(conventions.STACK_NAMES.physical)

    # The random provider reads no configuration; it is explicit because this
    # stack's file disables every package's default provider it uses.
    generator = random.Provider(f'{conventions.CLUSTER_NAME}-random')
    opts = pulumi.ResourceOptions(providers=[provider, generator])
    sealed = config.get_object(conventions.sealed.CONFIG_KEY)

    # cluster-infra.md §1's order. Nothing schedules before the CNI, so
    # everything is behind Cilium; cert-manager, the BGP session, monitoring,
    # the etcd snapshot, its restore-verify and the state table's upkeep are
    # behind the sealing controller, because the credential cert-manager's
    # solver uses, the session's password, the address alertmanager posts to,
    # the key the issue receiver writes issues with and the key the metrics
    # stores are backed up with, the keys the
    # snapshots are uploaded and read back with, the identity they are
    # decrypted with and the bundle the upkeep reaches the state backend with
    # are sealed values.
    # A chart that declares objects another chart defines is behind that
    # chart: the database operator's backup plugin and the GPU plugin's
    # operator declare cert-manager's, and the GPU plugin declares NFD's.
    internet_pool = internet_pool_members(physical)
    cilium = Cilium(
        'cilium',
        chart=versions.chart['cilium'],
        gateway_api_definitions=gateway_api_definitions,
        internet_pool=internet_pool,
        exposures=tuple(conventions.routes.EXPOSURES.values()),
        opts=opts,
    )
    sealing = SealedSecretsController(
        'sealed-secrets', chart=versions.chart['sealed-secrets'], after=[cilium], opts=opts
    )
    # The class a held pod names, which the API server refuses a pod for
    # until it exists: a component that declares a held pod is behind it.
    held = HeldPriority('held-priority', after=[cilium], opts=opts)
    # Worker-local IPv6 reconciler (`worker-v6` pool, SSA bindings on `wan-gw`
    # and `SiteForward` Services, and `CiliumCIDRGroup/home-delegated-prefix`)
    # plus the static `deny-home-delegated-prefix` CCNP.
    _ = WorkerGuaSync(
        'worker-gua-sync',
        image=versions.image['worker-gua-sync'],
        after=[cilium, held],
        opts=opts,
    )
    # The Gateways' answer to the node check, whose responder is held at the
    # home site, so it is behind the class too.
    _ = NodeCheck('node-check', image=versions.image['node-check'], after=[cilium, held], opts=opts)
    # Talos' own CoreDNS objects, patched rather than taken over; the rollout
    # the Deployment's patch waits for needs the CNI.
    _ = CoreDnsPerSite('coredns', after=[cilium], opts=opts)
    _ = BgpSession(
        'bgp',
        after=[cilium, sealing],
        password=sealed_ciphertext(conventions.sealed.BGP_PASSWORD, sealed),
        opts=opts,
    )
    cert_manager = CertManager(
        'cert-manager',
        chart=versions.chart['cert-manager'],
        after=[sealing],
        dns01_token=sealed_ciphertext(conventions.sealed.DNS01_TOKEN, sealed),
        certificates=cilium.gateways.certificates,
        certificates_namespace=cilium.gateways.namespace.metadata.name,
        opts=opts,
    )
    _ = PostgresOperator(
        'cloudnative-pg',
        operator_chart=versions.chart['cloudnative-pg'],
        barman_cloud_chart=versions.chart['plugin-barman-cloud'],
        after=[cert_manager],
        opts=opts,
    )
    # VolSync's controller watches volume snapshots, so it is behind their
    # definitions.
    snapshots = SnapshotDefinitions(
        'snapshot-definitions', definitions=snapshot_definitions(), after=[cilium], opts=opts
    )
    # The controller exits at its start when the kinds are not served.
    _ = SnapshotController(
        'snapshot-controller', image=versions.image['snapshot-controller'], after=[cilium, snapshots], opts=opts
    )
    # The driver's controller watches the snapshot kinds, and its snapshot
    # class is one of them.
    _ = TopoLvm(
        'topolvm',
        chart=versions.chart['topolvm'],
        image=versions.image['topolvm'],
        after=[cilium, snapshots],
        opts=opts,
    )
    # Its policy sets the held class on every mover, so it is behind the class
    # too.
    _ = VolSync(
        'volsync',
        chart=versions.chart['volsync'],
        mover=versions.image['volsync-mover'],
        after=[cert_manager, snapshots, held],
        opts=opts,
    )
    grafana_fronts, zones = _grafana_fronts(config, internet=internet_pool)
    _ = Monitoring(
        STACK_RELEASE,
        stack_chart=versions.chart[STACK_CHART],
        metrics_server_chart=versions.chart['metrics-server'],
        after=[cilium, sealing, held],
        alert_webhook=sealed_ciphertext(conventions.sealed.ALERT_WEBHOOK, sealed),
        github_alerts_key=sealed_ciphertext(conventions.sealed.GITHUB_ALERTS_KEY, sealed),
        issue_receiver_image=versions.image['issue-receiver'],
        github_sdk_image=versions.image['github-sdk'],
        backup_sizes_image=versions.image['backup-sizes'],
        kubeconfig_expiry=kubeconfig_expiry,
        writer_key=sealed_ciphertext(
            conventions.sealed.writer_key(conventions.MONITORING_NAMESPACE, conventions.BackupFamily.VM), sealed
        ),
        history_image=versions.image['metrics-history'],
        backup_image=versions.image['metrics-backup'],
        restore_image=versions.image['metrics-restore'],
        bucket_image=versions.image['metrics-bucket'],
        snapshot_image=versions.image['metrics-snapshot'],
        logs_image=versions.image['logs-store'],
        logs_agent_image=versions.image['logs-agent'],
        logs_datasource_image=versions.image['logs-datasource'],
        oci_metrics_key=sealed_ciphertext(conventions.sealed.OCI_METRICS, sealed),
        volume_ids=stack_volumes.volume_ids(physical, conventions.PHYSICAL_OUTPUTS.volume_ids),
        vnic_ids=stack_vnics.vnic_ids(physical, conventions.PHYSICAL_OUTPUTS.vnic_ids),
        oci_sdk_image=versions.image['oci-sdk'],
        dumps_image=versions.image['state-backend-dumps'],
        freshness_key=sealed_ciphertext(conventions.sealed.B2_FRESHNESS_DUMPS, sealed),
        address_reader_key=sealed_ciphertext(conventions.sealed.OCI_ADDRESS_READER, sealed),
        routes=GRAFANA_ROUTES,
        fronts=grafana_fronts,
        client=_grafana_client(sealed),
        opts=opts if zones is None else pulumi.ResourceOptions(providers=[provider, generator, zones]),
    )
    # Encrypted to the backup window, by the reading the state backend's dumps
    # are encrypted by, so one rotation moves both; and, after it, to the
    # restore-verify's own recipient, which no rotation moves, so the identity
    # the cluster holds opens each snapshot too.
    etcd_snapshots = EtcdSnapshots(
        'etcd-snapshots',
        image=versions.image['etcd-backup'],
        writer_key=sealed_ciphertext(conventions.sealed.ETCD_WRITER_KEY, sealed),
        recipients=(*committed.window_recipients(), etcd_backup.drill_recipient()),
        after=[cilium, sealing],
        opts=opts,
    )
    _ = EtcdRestoreVerify(
        'etcd-restore-verify',
        namespace=etcd_snapshots.namespace,
        image=versions.image['etcd-verify'],
        bucket_image=versions.image['etcd-verify-bucket'],
        reader_key=sealed_ciphertext(conventions.sealed.ETCD_READER_KEY, sealed),
        identity=sealed_ciphertext(conventions.sealed.ETCD_DRILL_IDENTITY, sealed),
        after=[cilium, sealing],
        opts=opts,
    )
    # As the role `upkeep`, which reads and deletes rows of the state table
    # and nothing else, with the bundle sealed for it.
    _ = StateUpkeep(
        'state-upkeep',
        image=versions.image['postgres-client'],
        bundle=sealed_ciphertext(conventions.sealed.STATE_UPKEEP_BUNDLE, sealed),
        after=[cilium, sealing],
        opts=opts,
    )
    node_features = NodeFeatureDiscovery(
        'node-feature-discovery', chart=versions.chart['node-feature-discovery'], after=[cilium], opts=opts
    )
    _ = IntelGpuPlugin(
        'intel-device-plugins',
        operator_chart=versions.chart['intel-device-plugins-operator'],
        gpu_chart=versions.chart['intel-device-plugins-gpu'],
        after=[cert_manager, node_features],
        opts=opts,
    )
    _ = Reloader('reloader', chart=versions.chart['reloader'], after=[cilium], opts=opts)
    # A scale set it runs is an application, a component of `apps`.
    _ = RunnerController(
        'actions-runner-controller',
        chart=versions.chart['gha-runner-scale-set-controller'],
        after=[cilium],
        opts=opts,
    )


def _grafana_fronts(
    config: pulumi.Config, *, internet: InternetPoolMembers
) -> tuple[Fronts, cloudflare.Provider | None]:
    """What Grafana's routes are declared with: the fronts `expose` reads, and the Cloudflare provider of their records.

    A roll that publishes a name declares its records through one Cloudflare
    provider opened with the zones token, the credential `dns` and `apps`
    open theirs with, in the zones the `dns` stack identifies (rfc-008 §5.5).
    A roll that publishes none, an empty one or a held row's, builds no
    provider and reads neither the token nor the identifiers: its fronts hold
    no zone.
    """
    published = GRAFANA_ROUTES and conventions.routes.public_names(
        (conventions.routes.Exposure(routes=GRAFANA_ROUTES),)
    )
    if not published:
        return Fronts(internet=internet, zone_ids={}), None
    zones = cloudflare.Provider(
        f'{conventions.CLUSTER_NAME}-cloudflare',
        api_token=config.require_secret(conventions.CLOUDFLARE_API_TOKEN),
    )
    zone_ids = stacks.reference(conventions.STACK_NAMES.dns).require_output(conventions.DNS_OUTPUTS.zone_ids)
    return Fronts(internet=internet, zone_ids=zone_ids), zones


def _grafana_client(sealed: object) -> grafana.PortalClient | None:
    """Grafana's client of the portal, with the portal's issuer and the ciphertext of its values; none, and no value read, for no client."""
    if GRAFANA_SSO_CLIENT is None:
        return None
    return grafana.PortalClient(
        row=GRAFANA_SSO_CLIENT,
        issuer=conventions.sso.issuer(conventions.routes.EXPOSURES[conventions.sso.PORTAL_APPLICATION]),
        values=sealed_ciphertext(conventions.sealed.GRAFANA_CLIENT, sealed),
    )
