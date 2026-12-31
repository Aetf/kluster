"""Monitoring: the VictoriaMetrics stack and metrics-server, and the in-cluster alert leg.

Item 6 of declarative/cluster-infra.md §1, with metrics-server from item 8
(rfc-007 §7, §8). The VictoriaMetrics stack chart brings the operator, the
database (vmsingle), the scraper (vmagent), the rule evaluator (vmalert),
alertmanager, Grafana, kube-state-metrics and the node exporter.

**The scheduler places it** (declarative/workloads.md §1), within one
constraint, the home site for a fact about nodes the scheduler cannot see
(`kluster.lib.k8s.Constraints`): alertmanager posts to Home Assistant at Home
Assistant's own address, which no cloud node has a route to (rfc-008 §4.1,
operations.md §4; `ALERTMANAGER_CONSTRAINTS`), and vmagent scrapes the homelab
host at its leg on the cluster VLAN, which none has either (`homelab_host`),
and etcd on every control plane, whose own listener a scraper there would not
reach (`etcd_scrape_spec`; `VMAGENT_CONSTRAINTS`). vmalert and the issue
receiver are held there by alertmanager, so that a cut between the home and
the cloud nodes, which vmalert's rules report, leaves vmalert somebody to tell
and alertmanager a receiver it reaches (`VMALERT_CONSTRAINTS`,
`issues.CONSTRAINTS`). Every other pod is free
(`UNCONSTRAINED`) but the stores and the metrics stores' backup jobs, which the
stores' claims keep to their nodes (`stores`, `logs`), and the node exporter and
the log agents, which run on every node they serve, at the class per-node agents
run at (`conventions.NODE_AGENT_PRIORITY_CLASS`), so no free pod placed on their
node first can leave them pending. Held at home, vmagent reads no cloud node
while the home site is down or cut off, so their series for that time are lost
rather than queued.

**Grafana is reached through the routes of its roll of route rows**, at the
name they give it, and signs in through the portal with the client it is
handed (`grafana`); with no row it is reached by a port-forward (rfc-007 §7.4),
and with no client it configures no sign-in. **An alert's chart is Grafana's**:
vmalert links each alert it raises to Grafana's Explore page of the alert's own
expression, from when it became active, at the same name.

**Two stores keep what is scraped** (`stores`): the chart's vmsingle, the
recent store, every series for a month; and the history store, a vmsingle the
component declares, the series of `stores.HISTORY_CLASS` alone, for two years
(`conventions.HISTORY_RETENTION`), so that every period of them compares with
every other. vmagent writes the history's class to it through a second remote
write, and vmalert writes its recording rules through vmagent, so they reach
both stores the same way. Grafana reads the history as a datasource of its own. Each store's volume is of `local`,
which binds on the node the first pod that mounts it is placed on and keeps
the store there, at the held priority, and each store's pod runs in the blockio class
`conventions.ETCD_DISK_WRITER`, which caps what it writes to the disk etcd
shares where that node is a control plane (cluster/nodes.md §1.2). **Each metrics store is
backed up hourly to the backup bucket and restores itself before it starts**
(`stores`), under the monitoring namespace's writer key on the bucket
(`stores.WRITER_KEY`), which `k8s-base` holds sealed. Each
backup is a row of the scheduled-job family
(`conventions.schedule.METRICS_BACKUPS`): one older than its period allows
raises `MetricsBackupStale`, and one whose last run failed
`MetricsBackupFailed` (`rules`).

**A log store keeps for a month the lines containers and the nodes' kernels
write** (`logs`): a VictoriaLogs, a `VLSingle` the component declares, on a
claim of `local` in the same blockio class, which drops its oldest day at a
bound derived from its claim's size, and is backed up nowhere: one whose claim
is made again starts empty. On every node an agent of a `VLAgent` the component
declares reads the kubelet's file of each run of each container there, and
Talos' of the node's kernel log, and sends their lines to the store, keeping
its position and a buffer bounded at a GiB in a directory on the node's disk,
in the same blockio class. A line an agent or the store counts as dropped
raises `LogsDropped` (`rules`), and one lost any other way raises nothing
(`logs`). A policy of its own admits to its port the scraper, the namespace's
log agents and every other node, and to its reading paths alone the nodes' disk
check and Grafana, and refuses every other pod. Another node is how an API
server there arrives with the request of a reader at the workstation, so every
process in that node's host network namespace reaches the port: Cilium tells
such a request by its node alone, and nothing narrower exists without a change
to Cilium's configuration (`logs`).

**OCI's volume and VNIC series are pulled into the stores every hour**
(`oci_metrics`): a CronJob runs `oci_pull`, a program of this repository
rendered into a ConfigMap, in the `oci-sdk` image, under the metrics reader's
key, which `k8s-base` holds sealed (`conventions.sealed.OCI_METRICS`). Its
targets are the volumes and the cloud nodes' VNICs the census declares, by
the OCIDs `physical` publishes for them. The pull is a row
of the scheduled-job family (`conventions.schedule.OCI_METRICS_PULL`): one older
than its period allows raises `OciMetricsPullStale`, and one whose last run
failed `OciMetricsPullFailed` (`rules`).

**The state backend is checked from here every hour** (`state_backend`) by a
CronJob per check, each running code of this repository rendered into one
ConfigMap. `state-backend-certificate` runs `state_backend_check`, a program,
in the same `oci-sdk` image, and reads the server certificate off a handshake
with the box, which needs no credential. `state-backend-checkpoint` runs
`state_backend_checkpoint`, a program, in that image too, and reads which box
OCI has the box's address assigned to against the box the checkpoint on the
forge's `main` records, under the address reader's key, which `k8s-base` holds
sealed (`conventions.sealed.OCI_ADDRESS_READER`). `state-backend-dumps` runs a
script in rclone's image and lists the dump prefix with the freshness key,
which `k8s-base` holds sealed (`conventions.sealed.B2_FRESHNESS_DUMPS`). Each
is a row of the scheduled-job family (`conventions.schedule.STATE_BACKEND_DUMPS`,
`STATE_BACKEND_CERTIFICATE`, `STATE_BACKEND_CHECKPOINT`): a `…Failed` alert for
a run that failed, and a `…Stale` alert for a check that has not passed in an
hour and a half, all naming physical/state-backend.md §6.

**The nodes' disks are checked every hour** (`node_disks`): the CronJob
`node-disk-check` runs `node_disk_check`, a program of this repository rendered
into a ConfigMap, in the same `oci-sdk` image, and asks the log store whether
any node's kernel reported a read or a write of a disk that failed. It needs
no credential. It is a row of the scheduled-job family
(`conventions.schedule.NODE_DISK_CHECK`): a finding, a store that does not
answer, or a node whose kernel log stopped arriving raises
`NodeDiskCheckFailed`, and a check that has not passed in an hour and a half
`NodeDiskCheckStale` (`rules`).

**What the chart would install that this cluster does not** is switched off
(`stack_values`): the sync job, a Helm hook that fetches rules and dashboards
off the upstream projects' default branches at install time, so that what a run
installs would depend on the day it ran; the default rules and dashboards that
job would fetch, which have no playbooks here; the scrape jobs for the
controller manager and the scheduler, which Talos binds to 127.0.0.1, and
for etcd, which the chart finds as a pod behind a Service and Talos runs as
a service of the host; and the operator's pre-delete cleanup, a second hook.
`helm.v4.Chart` drops hooks, so each is off rather than left to vanish
(cluster-infra.md §1.2).

**What vmagent scrapes** is held to what the stores keep. Every job is
scraped at one interval, `SCRAPE_INTERVAL` (`kluster.lib.monitoring.jobs`). The chart's kubelet scrapes, the
kubelet's own metrics and cAdvisor's among them, label a series with its
node's name and none of the node's labels (`KUBELET_RELABELING`): copied
onto every series, a node's labels take it past the 40 labels a store
accepts, and the store ignores the whole row. The API server's scrape drops
the buckets of the histogram families no reading needs
(`APISERVER_DROPPED_HISTOGRAMS`). etcd is scraped on its metrics listener on
each control plane by a node scrape of the component's own
(`etcd_scrape_spec`). A row a store ignores for any reason raises
`MetricsDropped` (`rules`). The log store's scrape and its agents' keep the
series `LogsDropped` reads alone (`logs`). The homelab host is a static
target, its node exporter at the host's own leg, and its scrape keeps the
series the host's rules read alone (`homelab_host`).

**kube-state-metrics publishes a database's last base backup**
(`custom_resources`): the time the Barman Cloud plugin records on each
database's `ObjectStore`, under the retention class the store is labelled
with, which the backup-freshness family reads under the class's reach
(`rules`), so a database is watched from its declaration on. It reads the
stores in every namespace, under a grant the chart adds to its role.

**How many files each backed claim's last copy read is served by a reader of
its own** (`backup_sizes`): a Deployment that lists the VolSync sources
carrying a retention class, reads the count off each one's status, and serves
it to vmagent's scrape, under a role that reads those sources and nothing
else. VolSync publishes no such count, so the reader is a layer of its own,
whose boundary and removal condition `backup_sizes` states. Copies that stay
empty raise `BackupEmpty`, and one the reader cannot read `BackupFilesUnread`
(`rules`).

**The control planes and the workloads are read by
`kluster.lib.monitoring.readings`**, each reading defined once: its
recording rule and the SLO alerts over it are rule groups of their own
(`rules.READING_GROUPS`), and the `Control planes` dashboard draws every
reading from the history store beside any earlier period (`dashboard`), a
`ConfigMap` the stack's dashboard sidecar hands to Grafana. The node
exporter's scrape, the Cilium agent's and Envoy's label each series with its
node (`NODE_EXPORTER_ENDPOINT`, `CILIUM_AGENT_ENDPOINT`,
`CILIUM_ENVOY_ENDPOINT`), as the operator's node scrapes do the kubelet's and
etcd's, since a reading or an alert of a node groups by it.

**Each metrics store's mutating endpoints take keys** (`AUTH_KEYS`): deleting series,
taking snapshots and forcing merges are otherwise open to any pod that
reaches the store's Service. Each key is generated into the stack's state
and reaches each vmsingle as a file of a Secret it mounts, so no rendered
object carries one; the backup jobs mount the snapshot key from it as a file
too, and send it in a request's body rather than in its address
(`stores`).

**The operator's webhook certificate is generated at render time and stays
put** across runs. The provider renders with a server-side dry run, which lets
a chart's `lookup` read the cluster, and the template reuses the Secret it
finds there (`vm-operator.certs`, while `admissionWebhooks.keepTLSSecret`
holds), so only the first install generates it. A render with no cluster
generates a fresh one every time.

**Grafana's admin password is generated by the program**, into its state, and
reaches the chart as a Secret of the component's own, named in
`grafana.admin.existingSecret`. The chart's own password is reused
through `lookup` too, but the checksum of it on the Deployment is not: with no
Secret to find, the annotation hashes a second draw rather than the password
the Secret gets, and once the Secret exists it hashes that password spelled
without the quotes the first render wrote, so the Deployment a first install
applies is never the one the next run renders. Given `existingSecret`, the
chart renders neither the Secret nor the annotation (grafana chart 12.7.3,
`templates/secret.yaml` L1 and `templates/deployment.yaml` L44), and nothing of
Grafana's depends on a draw or on what the cluster holds. Grafana takes the
password only as it creates its database, at the pod's first start, so the
Secret is immutable and carries no stated name (style/pulumi.md, "Resources
and their contents"): a replaced password reaches the pod under a new name,
and Grafana rolls onto it. The password guards nothing that outlives the pod,
since Grafana keeps no volume here, so it is escrowed nowhere.

**Every container the component runs for as long as the stack does takes
its memory and CPU from `memory.CONTAINERS`**, metrics-server too, and a
job's container is no row of it (`memory`); what monitoring is planned to
take at the home site is nodes.md §4.4's. Grafana is trimmed to stay within
that plan. It reads its datasources, the three stores, from its own chart's
configuration when it starts, rather than through a second sidecar watching
for them, a Python process as large as the dashboards' one: the chart's
checksum of that configuration is on Grafana's pod template, so a change to a
datasource rolls Grafana and it reads them again.
The dashboards' sidecar stays, since dashboards are declared by the components
that own them, each in its own namespace, under the `grafana_dashboard` label
(workloads.md §1). So whoever can write a ConfigMap in any namespace can put a
dashboard into Grafana: the stacks' programs, an administrator of the cluster,
and a controller whose role covers them. No role this repository writes gives
that to an application's pod. A dashboard's queries run as the person who opens
it. Grafana
installs no plugin at start: by default it downloads a set from grafana.com on
every start, into its pod's disk, so that what runs would depend on the day it
started, and none of them reads a datasource this cluster has. The one plugin
it does take, the log store's data source, is a volume of its pod (`grafana`).

**The alert leg** is alertmanager's two receivers and the routes between
them (`receiver_spec`, cluster/architecture.md §4.3). One is Home Assistant's
webhook for alertmanager, an automation apart from the one the operations
repository posts to (operations.md §4 says why). Only
the webhook's id is sealed, `conventions.sealed.ALERT_WEBHOOK`; its
SealedSecret renders the URL around it, Home Assistant's own address from
`conventions.HOME_ASSISTANT` with its port and webhook path (`webhook_url`),
and the receiver reads that URL through the operator's `url_secret`, so the id
is in no rendered configuration. The other is the issue receiver (`issues`),
a Deployment and a Service of this component, which writes each alert's issue
in the ops repository under the alerts App's key, which `k8s-base` holds
sealed (`conventions.sealed.GITHUB_ALERTS_KEY`), and which vmagent scrapes for
its count of the writes it completed. Beside it in its pod, the commenter
(`commenter`), a program of this repository rendered into a ConfigMap and
run in the `github-sdk` image under the same key, takes alertmanager's posts
first, relays each to the receiver, and comments once on the issue of each
recurrence; a check-in is never commented. The rules are `rules.rule_groups`,
among them the two check-ins, each repeated on a short interval of its own, the
cluster's to Home Assistant, which holds only while that count rises, and
the issue leg's to the issue receiver, and
the scrape-target family over every job the other alerts read, which reads
each job by the `job` label `scrape_jobs` gives it. Beside them, in a rule
object of its own, is `rules.kubeconfig_copy`, built from the expiry the stack
hands in: the one rule whose expression is not a constant.

**Scrape objects for Cilium and TopoLVM** are declared here rather than in
their components: they are instances of definitions this chart installs, and
Cilium is installed long before it. The chart declares its own for the
kubelet, the API server and the cluster DNS the same way. The scrape of
TopoLVM's node pods keeps each node's thin pool and volume group, and the
count the pool's reading is held to (`TOPOLVM_NODE_ENDPOINT`), which the
volumes' alerts read (`rules`).

The operator's objects -- the receivers and routes, the rules, the scrape
objects, the history store, the log store and its agents -- are declared through
`operator_objects`, a layer of its own while the type check cannot afford
the SDK generated for them.

Each operator resource -- the chart's (`operator_updates.CHART_RESOURCES`)
and each the component declares itself, the history store, the log store
and its agents -- carries the digest of what it is rendered from in its
`managedMetadata`
(`operator_updates`), a layer of its own while the operator leaves a field
a resource stops setting on the workload.

The namespace is `privileged`, for the node exporter (rfc-007 §8) and the
log agents' host paths (`logs`).
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s
import pulumi_random as random

import kluster.conventions.schedule as schedule
from kluster import conventions
from kluster.components.apps.exposure import expose
from kluster.components.cilium import InternetPoolMembers, worker_gua_sync
from kluster.components.monitoring import (
    backup_sizes,
    custom_resources,
    dashboard,
    grafana,
    homelab_host,
    issues,
    logs,
    memory,
    node_disks,
    oci_metrics,
    rules,
    state_backend,
    stores,
)
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.operator_updates import marked_spec, marked_values
from kluster.components.monitoring.stores import Store
from kluster.conventions.alert import Tier
from kluster.conventions.routes import ROUTE_LABEL, Exposure
from kluster.lib.k8s import (
    UNCONSTRAINED,
    Ciphertext,
    LooserLevel,
    PodSecurity,
    at_home,
    helm_chart,
    immutable_config_map,
    namespace,
    sealed_value,
)
from kluster.lib.monitoring.grafana import LOGS_DATASOURCE, LOGS_DATASOURCE_TYPE, SIDECAR_LABEL
from kluster.lib.monitoring.jobs import (
    CILIUM_AGENT_JOB,
    CILIUM_ENVOY_JOB,
    ETCD_JOB,
    KUBE_STATE_METRICS_JOB,
    KUBELET_JOB,
    SCRAPE_INTERVAL,
    TOPOLVM_NODE_JOB,
)
from kluster.lib.monitoring.vmsingle import STACK_CHART, stack_fullname
from kluster.lib.versions import ChartPin, ImagePin
from putils import Component

__all__ = (
    'APISERVER_DROPPED_HISTOGRAMS',
    'AUTH_KEYS',
    'AUTH_KEYS_SECRET',
    'CILIUM_AGENT_ENDPOINT',
    'CILIUM_ENVOY_ENDPOINT',
    'CILIUM_SCRAPES',
    'ETCD_DROPPED',
    'EVALUATION_INTERVAL',
    'GRAFANA_PASSWORD_KEY',
    'GRAFANA_USER_KEY',
    'HEARTBEAT_GROUP_INTERVAL',
    'HISTORY_DATASOURCE',
    'HISTORY_SIZE',
    'ISSUE_RECEIVER',
    'KUBELET_RELABELING',
    'KUBE_STATE_METRICS_ENDPOINT',
    'NODE_EXPORTER_ENDPOINT',
    'NODE_EXPORTER_USER',
    'RECEIVER',
    'RECENT_DATASOURCE',
    'RECENT_SIZE',
    'SNAPSHOTS_MAX_AGE',
    'TOPOLVM_NODE_ENDPOINT',
    'TOPOLVM_NODE_LABELS',
    'VMAGENT_CONSTRAINTS',
    'VMALERT_CONSTRAINTS',
    'WEBHOOK_URL_KEY',
    'CiliumScrape',
    'Monitoring',
    'etcd_scrape_spec',
    'history_store_spec',
    'metrics_server_values',
    'receiver_spec',
    'scrape_jobs',
    'stack_values',
    'webhook_url',
)

#: alertmanager's receiver for Home Assistant's webhook for alertmanager, and
#: the name of the `VMAlertmanagerConfig` that declares both receivers and the
#: routes between them (`receiver_spec`).
RECEIVER = 'home-assistant'

#: alertmanager's receiver for the issue receiver (`issues`).
ISSUE_RECEIVER = issues.NAME

#: The keys of the Secret Grafana's admin credentials are read from, which the
#: chart is told to read.
GRAFANA_USER_KEY = 'admin-user'
GRAFANA_PASSWORD_KEY = 'admin-password'
#: The admin's user name, the chart's own default.
GRAFANA_ADMIN_USER = 'admin'

#: How often alertmanager may send a new notification for the check-in's group,
#: which bounds how late a repeat is: at most one interval after
#: its repeat interval has passed.
HEARTBEAT_GROUP_INTERVAL = dt.timedelta(minutes=1)

#: How often vmalert evaluates every rule. Stated rather than left to the
#: chart: with `SCRAPE_INTERVAL`, it is how long a CronJob's status takes to
#: reach the scheduled-job family's rules, which `conventions.schedule.REPORT_LAG`
#: leaves room for.
EVALUATION_INTERVAL = dt.timedelta(seconds=20)

#: kube-state-metrics' one scrape endpoint, which the scheduled-job family
#: reads every CronJob's status from. Stated whole, since the chart's list of
#: endpoints is replaced rather than merged: the chart's own endpoint at
#: victoria-metrics-k8s-stack 0.91.2 (`values.yaml`, `kube-state-metrics.vmScrape`),
#: with the two settings the family relies on written out rather than left to
#: the chart's defaults. `honorLabels` keeps the labels kube-state-metrics
#: publishes over the target's, so a CronJob's series carries the CronJob's
#: own namespace rather than the namespace kube-state-metrics runs in, which
#: is the namespace a row's rules select it by; the workload family's
#: alerts name a pod's and a workload's namespace the same way. The interval
#: is vmagent's, `SCRAPE_INTERVAL`, which `conventions.schedule.REPORT_LAG`
#: leaves room for.
KUBE_STATE_METRICS_ENDPOINT: Mapping[str, Any] = {
    'port': 'http',
    'interval': conventions.duration(SCRAPE_INTERVAL),
    'honorLabels': True,
    'metricRelabelConfigs': [{'action': 'labeldrop', 'regex': '(uid|container_id|image_id)'}],
}

#: The relabeling of the chart's kubelet scrapes, which the chart builds from
#: one spec (`kubelet.vmScrape.spec`): the kubelet's own metrics, cAdvisor's
#: and the probes'. In place of the chart's, which maps
#: every node label onto every series. A node carries tens of labels,
#: node-feature-discovery's most of them, and a series that takes them all
#: crosses the 40 labels vmsingle accepts (`-maxLabelsPerTimeseries`), which
#: ignores the whole row. The node's name is the one node label a reading
#: groups by, and the operator labels every node scrape's targets with it as
#: `node` already. The other two entries are the chart's, kept.
KUBELET_RELABELING: tuple[Mapping[str, Any], ...] = (
    {'sourceLabels': ['__metrics_path__'], 'targetLabel': 'metrics_path'},
    {'targetLabel': 'job', 'replacement': KUBELET_JOB},
)

#: The node exporter's one scrape endpoint: the chart's, with the name of the
#: node each series is read on written onto it as `node`. The chart scrapes
#: the exporter's pods behind its Service, and the operator labels such a
#: target with its pod and none of its node (`servicescrape.go` L120-175 at
#: operator v0.74.0), while a reading of a node groups by `node`, as it does
#: the kubelet's series and etcd's, which the operator's node scrapes label
#: so. The legacy cluster's node exporter labels its series the same way
#: (cluster/migration.md §2.1), so a reading of a node reads both clusters
#: alike. Stated whole, since Helm replaces a list: the chart's drop of the
#: kubelet's pod mounts is kept (`values.yaml` L2205-2210 at stack chart
#: 0.91.2).
NODE_EXPORTER_ENDPOINT: Mapping[str, Any] = {
    'port': 'metrics',
    'relabelConfigs': [{'sourceLabels': ['__meta_kubernetes_pod_node_name'], 'targetLabel': 'node'}],
    'metricRelabelConfigs': [
        {'action': 'drop', 'sourceLabels': ['mountpoint'], 'regex': '/var/lib/kubelet/pods.+'},
    ],
}

#: The node exporter's user, its group and its pod's `fsGroup`: a number that
#: is its own, since the exporter sees every process of its node, and `/proc`
#: opens a process's environment and files to that process's user and group
#: (declarative/cluster-infra.md §0). No other pod may state it, and no image,
#: chart or service of the host assigns it, which is what a number that
#: replaced it would have to meet. The chart's default is `nobody`, which any
#: pod is free to run as.
NODE_EXPORTER_USER = 29100

#: The API server's histogram families whose buckets are dropped at scrape:
#: the largest of its series, read by no reading the cluster keeps. Their
#: `_count` and `_sum` stay, so a family's rate and mean are still answered.
APISERVER_DROPPED_HISTOGRAMS: tuple[str, ...] = (
    'etcd_request_duration_seconds',
    'apiserver_request_sli_duration_seconds',
    'apiserver_request_body_size_bytes',
    'apiserver_watch_list_duration_seconds',
    'apiserver_watch_cache_read_wait_seconds',
    'apiserver_watch_events_sizes',
    'apiserver_response_sizes',
)

#: The API server's one scrape endpoint at the chart's values, which the drop
#: list is added to: Helm replaces a list whole, so the endpoint is restated
#: rather than amended.
_APISERVER_ENDPOINT: Mapping[str, Any] = {
    'bearerTokenFile': '/var/run/secrets/kubernetes.io/serviceaccount/token',
    'port': 'https',
    'scheme': 'https',
    'tlsConfig': {'caFile': '/var/run/secrets/kubernetes.io/serviceaccount/ca.crt', 'serverName': 'kubernetes'},
}

#: The families of etcd's metrics listener dropped at scrape, as regular
#: expressions over the metric's name: the gRPC server's per-method series,
#: and etcd's debugging series, which etcd itself names unstable. Together
#: they are most of a member's series.
ETCD_DROPPED: tuple[str, ...] = ('grpc_server_.*', 'etcd_debugging_.*')


def scrape_jobs(release: str, chart: str) -> tuple[rules.ScrapeJob, ...]:
    """The scrape jobs whose series the rules read by name alone, each by the `job` label vmagent gives it.

    The operator's scrape of one of its own objects -- a vmsingle, vmagent,
    vmalert or alertmanager -- takes the job from the name of the object's Service
    (`servicescrape.go` L209-220 at operator v0.74.0), which is the object's
    `PrefixedName`; the stack names its objects `stack_fullname`, and the
    history store is the component's. kube-state-metrics' is
    `KUBE_STATE_METRICS_JOB`.

    What each exports is the namespace its exporter names its families in:
    `kube_` for kube-state-metrics, the API server's own `kube_apiserver_`
    families apart, `alertmanager_`, `vmagent_` and `vmalert_` for those three, and
    `backup_claim_` for the backup-sizes reader, whose job is its own
    (`backup_sizes.JOB`).
    VictoriaMetrics names every one of its components' series `vm_`, so a
    `vm_` name is claimed by the components whose source registers it: the
    count of rows a limit ignored by the stores' ingestion and by vmagent
    (`lib/timeserieslimits`, which `app/vmagent` and `app/vminsert` import
    and `app/vmalert` does not, at VictoriaMetrics v1.150.0).

    Nothing the program declares holds these claims, since none of these
    scrapes keeps only what it names: the recent store holds them, and operations.md
    §6.4 gives the queries that read them, which are run again when an
    exporter changes.
    """
    fullname = stack_fullname(release, chart)
    ignored_rows = 'vm_rows_ignored_total'
    return (
        rules.ScrapeJob(KUBE_STATE_METRICS_JOB, 'kube_(?!apiserver_).+'),
        rules.ScrapeJob(f'vmalertmanager-{fullname}', 'alertmanager_.+'),
        rules.ScrapeJob(stores.vmagent_service(release, chart), f'vmagent_.+|{ignored_rows}'),
        rules.ScrapeJob(f'vmalert-{fullname}', 'vmalert_.+'),
        *(rules.ScrapeJob(store.workload, ignored_rows) for store in stores.stores(release, chart)),
        rules.ScrapeJob(backup_sizes.JOB, backup_sizes.EXPORTS),
        rules.ScrapeJob(worker_gua_sync.JOB, worker_gua_sync.EXPORTS),
    )


#: The keys vmsingle's mutating endpoints take, by the flag that sets each:
#: deleting series, taking snapshots, and forcing a merge. A flag left unset
#: leaves its endpoint open to any caller that reaches the store.
AUTH_KEYS: tuple[str, ...] = ('deleteAuthKey', 'snapshotAuthKey', 'forceMergeAuthKey')

#: The Secret holding `AUTH_KEYS`, one key of it per flag, which vmsingle
#: mounts whole (`vmsingle.go` L340-354 of
#: `internal/controller/operator/factory/vmsingle/` at operator v0.74.0). A
#: store reads a key's file again, at most every two seconds, as it checks a
#: request (`lib/flagutil/password.go` L54-85 at VictoriaMetrics v1.150.0), and
#: the kubelet keeps a directory a Secret is mounted as current, so a running
#: store follows a change of key and the Secret keeps the name the stores'
#: mount paths carry.
AUTH_KEYS_SECRET = 'vmsingle-auth-keys'

#: Where the operator mounts each Secret a VictoriaMetrics object lists in its
#: `secrets`, under the Secret's name.
_SECRETS_DIR = '/etc/vm/secrets'

#: The history store's claim, its reservation in its node's pool and the size
#: of its volume (cluster/storage.md §2). On 2026-12-20 the store held 0.81 GB
#: after its first 33 days and took in 37 million samples a day at 0.89 bytes
#: each, its index counted, 33 MB a day. So this is about half a year of it
#: below the 85 % at which `ClaimFilling` asks for more, which the operator
#: gives the claim in place once this is raised. The store stops growing once
#: it holds `conventions.HISTORY_RETENTION`: 24 GB of it at that rate, and at
#: most a month more in parts not yet deleted, which 28 GiB holds below the
#: 85 %.
HISTORY_SIZE = '8Gi'

#: The recent store's claim, its reservation in its node's pool and the size
#: of its volume (cluster/storage.md §2). On 2026-12-20 the store held 4.8 GB
#: after its first 31 days and took in 505 million samples a day at 0.35 bytes
#: each, its index counted, 178 MB a day. It keeps a month's samples in parts
#: of that month's own, and deletes a part once its newest sample is past
#: `stores.RECENT_RETENTION`, so it holds up to two months of samples, 11 GB.
#: That leaves room for about a third more below the 85 % at which
#: `ClaimFilling` asks for more, for the series of the workloads to come. Each
#: merge's output, beside the parts it merges, takes a quarter of what is free
#: at most (`removeStaleParts` and `getMaxBigPartSize`,
#: `lib/storage/partition.go`, at v1.150.0).
RECENT_SIZE = '16Gi'

#: How long a store keeps a snapshot before deleting it: well past any backup
#: run's deadline, so no run loses the snapshot it is copying.
SNAPSHOTS_MAX_AGE = dt.timedelta(days=1)

#: The recent store as Grafana's default datasource, its name and its `uid`.
#: The chart writes the name of the first datasource under
#: `defaultDatasources.victoriametrics` into the link vmalert puts on each
#: alert, so that value is set from this too, and the link opens this
#: datasource.
RECENT_DATASOURCE = 'VictoriaMetrics'

#: The history store as Grafana's datasource, beside the recent store's.
HISTORY_DATASOURCE = 'VictoriaMetrics history'

#: The log store as Grafana's datasource, by the name a person picks it by in
#: Explore. A panel names it by its `uid` (`LOGS_DATASOURCE`).
LOGS_DATASOURCE_NAME = 'VictoriaLogs'


#: Alertmanager's constraints: the home site, since it posts to Home
#: Assistant at Home Assistant's own address, which no cloud node has a
#: route to: KubeSpan carries the members' addresses alone (rfc-008 §4.1).
ALERTMANAGER_CONSTRAINTS = at_home(
    'posts to Home Assistant at its home address (`conventions.HOME_ASSISTANT`), which no cloud node reaches',
)

#: vmagent's constraints: the home site, by either of two of its targets
#: alone, so that a change to one leaves vmagent held by the other.
VMAGENT_CONSTRAINTS = at_home(
    'scrapes the homelab host at its leg on the cluster VLAN (`conventions.HOMELAB_HOST_LEG_IPV4`), which no cloud node reaches',
) & at_home(
    "scrapes etcd at each control plane's internal address, where the node firewall drops a call from that node's own pods, "
    'and every cloud node is a control plane',
)

#: vmalert's constraints: the home site, by alertmanager alone. On a cloud node
#: a cut between the two sites, which `rules.CLOUD_NODES_UNREACHABLE` is for,
#: would leave it nobody to tell. The recent store it evaluates from states no
#: site: its claim keeps it to the node it bound on, and only where that is at
#: home too is a rule evaluated through the cut.
VMALERT_CONSTRAINTS = at_home(
    'posts its alerts to alertmanager, which is held at the home site (`ALERTMANAGER_CONSTRAINTS`), '
    'and has to reach it while the home is cut off from the cloud nodes',
)


def _store_keys() -> dict[str, object]:
    """What a vmsingle reads its mutating endpoints' keys from, a file per flag of the mounted Secret, and its snapshots' age.

    A snapshot a backup cut off at its deadline leaves behind holds its parts'
    hard links, and so keeps every part merged away since on disk;
    `-snapshotsMaxAge` deletes it once `SNAPSHOTS_MAX_AGE` has passed.
    """
    return {
        'secrets': [AUTH_KEYS_SECRET],
        'extraArgs': {
            **{flag: f'file://{_SECRETS_DIR}/{AUTH_KEYS_SECRET}/{flag}' for flag in AUTH_KEYS},
            'snapshotsMaxAge': conventions.duration(SNAPSHOTS_MAX_AGE),
        },
    }


def _restore(restore: Sequence[Mapping[str, Any]]) -> dict[str, object]:
    """A vmsingle's restore: its init containers, and the volumes they mount beside its data."""
    return {'initContainers': [dict(it) for it in restore], 'volumes': stores.restore_volumes()}


def stack_values(
    release: str,
    chart: ChartPin,
    *,
    restore: Sequence[Mapping[str, Any]],
    grafana_values: Mapping[str, object] | None = None,
    grafana_address: str | None = None,
) -> dict[str, object]:
    """The VictoriaMetrics stack chart's values, installed as `release` from `chart`.

    Each pod under its constraints, the chart's extras off, every container's
    resources from `memory.CONTAINERS`, Grafana trimmed and given the three
    stores as its datasources, the recent store's retention and keys, and the
    history store written to and read. `restore` holds the
    recent store's restore containers, and `grafana_values` what Grafana takes
    from its route rows and its client (`grafana.values`), laid over its own.
    `grafana_address` is where Grafana answers (`grafana.address`), which
    vmalert links each alert's chart under: the chart writes the rest of the
    link, and its own default names no host (`vm.alert.spec` in
    `templates/_helpers.tpl` at 0.91.2). None leaves that default.
    Last, each VM resource is marked with the digest of what it is rendered
    from (`operator_updates`), so what is laid over these values, as the
    component lays Grafana's admin, is what no VM resource is rendered from.
    """
    values = _stack_values(release, chart, restore)
    if grafana_values:
        values = memory.merged(values, {'grafana': grafana_values})
    if grafana_address is not None:
        values = memory.merged(values, {'vmalert': {'spec': {'extraArgs': {'external.url': grafana_address}}}})
    values = memory.merged(values, memory.chart_values(STACK_CHART))
    return marked_values(chart, values)


def _stack_values(release: str, chart: ChartPin, restore: Sequence[Mapping[str, Any]]) -> dict[str, object]:
    recent, history = stores.stores(release, chart.name)
    return {
        # Fetches rules and dashboards at install time, and is a hook.
        'syncJob': {'enabled': False},
        # What the sync job would fetch. Off on their own as well, so that
        # neither arrives should the job ever run.
        'defaultRules': {'enabled': False},
        'defaultDashboards': {'enabled': False},
        # Talos binds the controller manager and the scheduler to 127.0.0.1,
        # and runs etcd as a service of the host rather than a pod, which the
        # chart's etcd job finds through a Service: each job would scrape
        # nothing and alert on its own absence (rfc-007 §7.1). etcd is
        # scraped by the component's own node scrape (`etcd_scrape_spec`).
        'kubeControllerManager': {'enabled': False},
        'kubeScheduler': {'enabled': False},
        'kubeEtcd': {'enabled': False},
        # Read by every scrape the chart builds from this spec, cAdvisor's among them.
        'kubelet': {'vmScrape': {'spec': {'relabelConfigs': [dict(entry) for entry in KUBELET_RELABELING]}}},
        'prometheus-node-exporter': {
            'vmScrape': {'spec': {'endpoints': [dict(NODE_EXPORTER_ENDPOINT)]}},
            # A per-node agent its DaemonSet keeps on its node, where a free pod
            # placed first could otherwise leave it no room it can preempt
            # for; the class per-node agents run at, as Cilium's agent does.
            'priorityClassName': conventions.NODE_AGENT_PRIORITY_CLASS,
            'securityContext': {
                'runAsUser': NODE_EXPORTER_USER,
                'runAsGroup': NODE_EXPORTER_USER,
                'fsGroup': NODE_EXPORTER_USER,
            },
            # The other half of the exporter's rule (cluster-infra.md §0):
            # its user stays the one it starts as.
            'containerSecurityContext': {
                'allowPrivilegeEscalation': False,
                'capabilities': {'drop': ['ALL']},
            },
        },
        'kubeApiServer': {
            'vmScrape': {
                'spec': {
                    'endpoints': [
                        {
                            **_APISERVER_ENDPOINT,
                            'metricRelabelConfigs': [
                                {
                                    'action': 'drop',
                                    'sourceLabels': ['__name__'],
                                    'regex': '|'.join(f'{family}_bucket' for family in APISERVER_DROPPED_HISTOGRAMS),
                                }
                            ],
                        }
                    ],
                },
            },
        },
        'victoria-metrics-operator': {
            # The stack turns the operator chart's pre-delete hook on; a hook
            # is off rather than left to vanish.
            'crds': {'cleanup': {'enabled': False}},
            # The chart's default, stated: it is what keeps the webhook's
            # certificate from being generated afresh on every run.
            'admissionWebhooks': {'keepTLSSecret': True},
            **UNCONSTRAINED.pod_fields_json(),
        },
        'vmsingle': {
            'spec': {
                **stores.store_pod(),
                # Stated rather than left to the cluster's default class: a
                # claim made before any class is the default would be made with
                # none, and never bind.
                'storage': {
                    'storageClassName': conventions.SC_LOCAL,
                    'resources': {'requests': {'storage': RECENT_SIZE}},
                },
                'retentionPeriod': conventions.duration(stores.RECENT_RETENTION),
                # Each key read from its file at start, so none is in the
                # object the operator renders the store's arguments from. Beside
                # them, what a query may take of this store, which every alert
                # is evaluated from.
                **memory.merged(
                    _store_keys(),
                    {
                        'extraArgs': {
                            'search.maxMemoryPerQuery': f'{memory.RECENT_QUERY_BOUND}MiB',
                            'search.maxConcurrentRequests': str(memory.RECENT_QUERIES_AT_ONCE),
                            'search.logQueryMemoryUsage': f'{memory.RECENT_QUERY_LOGGED}MiB',
                        }
                    },
                ),
                **_restore(restore),
            },
        },
        'vmagent': {
            'spec': {
                **VMAGENT_CONSTRAINTS.pod_fields_json(),
                'scrapeInterval': conventions.duration(SCRAPE_INTERVAL),
            },
            'additionalRemoteWrites': [stores.history_remote_write(history)],
        },
        # The recording rules reach the stores through vmagent, so the history
        # keeps those of its class as it keeps scraped series.
        'vmalert': {
            'spec': {
                **VMALERT_CONSTRAINTS.pod_fields_json(),
                'evaluationInterval': conventions.duration(EVALUATION_INTERVAL),
                # Every `VMRule` in every namespace: a component that declares a
                # CronJob and its rules beside it, as a database's drill does,
                # declares them in its application's namespace. The chart's
                # default too, stated so that a chart bump cannot drop it.
                'selectAllByDefault': True,
            },
            'remoteWriteVMAgent': True,
        },
        # The datasource vmalert's alert links open (`RECENT_DATASOURCE`).
        # The chart renders no datasources from this while Grafana's
        # datasource sidecar is off.
        'defaultDatasources': {'victoriametrics': {'datasources': [{'name': RECENT_DATASOURCE}]}},
        'alertmanager': {
            'spec': {
                **ALERTMANAGER_CONSTRAINTS.pod_fields_json(),
                # The receivers and their routes are a VMAlertmanagerConfig,
                # whose top route the operator otherwise confines to alerts
                # carrying its own namespace's label; between them the two
                # receivers take every alert, whatever its namespace, and the
                # two check-ins carry no namespace at all.
                'disableNamespaceMatcher': True,
            },
        },
        'grafana': {
            **UNCONSTRAINED.pod_fields_json(),
            # The datasources are the chart's own configuration, read at
            # start, and its checksum on the pod template rolls Grafana when
            # they change; the sidecar that would follow them is off.
            'sidecar': {
                'datasources': {'enabled': False},
                # A file of the one directory Grafana reads is named by its
                # ConfigMap's namespace and name before its key, so no
                # dashboard takes another's place.
                'enableUniqueFilenames': True,
                # The dashboards' sidecar writes them to the root of the volume
                # it shares with Grafana, and the chart renders where Grafana
                # reads them from this same value. The stack's default is a
                # folder under that root which only the sidecar's first write
                # creates, and a Grafana that starts ahead of that write logs
                # an error for the folder it cannot read.
                #
                # It watches the ConfigMaps of every namespace, where the
                # chart's default is its own namespace, since a component
                # declares its dashboard in its own (workloads.md §1). The
                # chart's ClusterRole lets it read them all already
                # (`templates/clusterrole.yaml`, grafana chart 12.7.3).
                # Secrets, which the default collects as well, it leaves alone.
                #
                # It asks Grafana for no reload, so it is handed no credential
                # of Grafana's: Grafana reads the directory again every 30
                # seconds by itself (`updateIntervalSeconds` of the chart's
                # provider), which is soon enough for a dashboard.
                'dashboards': {
                    'defaultFolderName': '',
                    'searchNamespace': ['ALL'],
                    'resource': 'configmap',
                    'skipReload': True,
                },
            },
            'datasources': {
                'datasources.yaml': {
                    'apiVersion': 1,
                    'datasources': [
                        {
                            'name': RECENT_DATASOURCE,
                            'uid': RECENT_DATASOURCE,
                            'type': 'prometheus',
                            'access': 'proxy',
                            'url': recent.url,
                            'isDefault': True,
                        },
                        {
                            'name': HISTORY_DATASOURCE,
                            'uid': conventions.HISTORY_STORE,
                            'type': 'prometheus',
                            'access': 'proxy',
                            'url': history.url,
                            'isDefault': False,
                        },
                        {
                            'name': LOGS_DATASOURCE_NAME,
                            'uid': LOGS_DATASOURCE,
                            'type': LOGS_DATASOURCE_TYPE,
                            'access': 'proxy',
                            'url': logs.URL,
                            'isDefault': False,
                        },
                    ],
                },
            },
            'env': {
                'GF_PLUGINS_PREINSTALL_DISABLED': 'true',
                'GOGC': str(memory.GRAFANA_GOGC),
            },
        },
        'kube-state-metrics': {
            **UNCONSTRAINED.pod_fields_json(),
            'vmScrape': {'spec': {'endpoints': [dict(KUBE_STATE_METRICS_ENDPOINT)]}},
            # The series it publishes off custom resources, a database's
            # last base backup among them, and its grant to read them.
            **custom_resources.values(),
        },
    }


def metrics_server_values() -> dict[str, object]:
    """metrics-server's values: a free pod, with its memory, and reading each kubelet over the TLS it serves.

    Talos' kubelet serves a self-signed certificate, which no cluster authority
    signs, so metrics-server is told not to verify it; the stack's own kubelet
    scrapes skip the same verification at the chart's defaults. The
    acceptance, its actor and the clause it fails, are recorded in
    item 6 of declarative/cluster-infra.md §1.
    """
    return memory.merged(
        {'args': ['--kubelet-insecure-tls'], **UNCONSTRAINED.pod_fields_json()},
        memory.chart_values(memory.METRICS_SERVER_CHART),
    )


@dataclass(frozen=True)
class CiliumScrape:
    """One of Cilium's workloads, as vmagent finds its pods, and the endpoints its metrics are served on."""

    name: str
    selector: Mapping[str, str]
    endpoints: tuple[Mapping[str, Any], ...]


#: The Cilium agent's own metrics endpoint, with the name of the node the agent
#: runs on written onto each series as `node`, and a stated `job`
#: (`CILIUM_AGENT_JOB`). A reading of a node groups by `node`, and the
#: operator labels a pod's target with its pod and none of its node; and the
#: operator's default job is the scrape object's namespace and name
#: (`podscrape.go` L144-153 at operator v0.74.0), which is autonamed. The
#: endpoint's own relabeling runs after both (L175-177), so it overrides the
#: job. The reading of each node's paths to the others
#: (`kluster.lib.monitoring.readings`) reads the agent's health probes here.
CILIUM_AGENT_ENDPOINT: Mapping[str, Any] = {
    'port': 'prometheus',
    'relabelConfigs': [
        {'sourceLabels': ['__meta_kubernetes_pod_node_name'], 'targetLabel': 'node'},
        {'targetLabel': 'job', 'replacement': CILIUM_AGENT_JOB},
    ],
}

#: Envoy's metrics endpoint, with its node and a stated `job`
#: (`CILIUM_ENVOY_JOB`) on each series, for the reasons the agent's has them.
CILIUM_ENVOY_ENDPOINT: Mapping[str, Any] = {
    'port': 'envoy-metrics',
    'relabelConfigs': [
        {'sourceLabels': ['__meta_kubernetes_pod_node_name'], 'targetLabel': 'node'},
        {'targetLabel': 'job', 'replacement': CILIUM_ENVOY_JOB},
    ],
}

#: Cilium's four metrics endpoints, in the pod labels and port names of the
#: pinned chart (the agent's and Envoy's DaemonSets and the operator's
#: Deployment, with the metrics the cilium component enables): the
#: agent's own (`CILIUM_AGENT_ENDPOINT`) and Hubble's on the agent, Envoy's
#: (`CILIUM_ENVOY_ENDPOINT`), and the operator's. Each is on the host network,
#: at a port the node firewall opens to the cluster's own ranges
#: (`components.talos.POD_REACHED_PORTS`).
CILIUM_SCRAPES: tuple[CiliumScrape, ...] = (
    CiliumScrape('cilium-agent', {'k8s-app': 'cilium'}, (CILIUM_AGENT_ENDPOINT, {'port': 'hubble-metrics'})),
    CiliumScrape('cilium-envoy', {'k8s-app': 'cilium-envoy'}, (CILIUM_ENVOY_ENDPOINT,)),
    CiliumScrape('cilium-operator', {'io.cilium/app': 'operator'}, ({'port': 'prometheus'},)),
)

#: The pods of TopoLVM's node DaemonSet, by the labels its chart gives them
#: (`topolvm.selectorLabels` and the component label of
#: `templates/node/daemonset.yaml` at TopoLVM v0.43.0).
TOPOLVM_NODE_LABELS: Mapping[str, str] = {
    'app.kubernetes.io/name': 'topolvm',
    'app.kubernetes.io/component': 'node',
}

#: The node pods' metrics endpoint, under a stated `job` (`TOPOLVM_NODE_JOB`)
#: and with the pod's node on every series. The driver names its node on the
#: thin pool's and the volume group's own series, as the same label, so the
#: endpoint keeps a series' label over the target's rather than rename one to
#: `exported_node`. Of everything the driver serves, its runtime's and its
#: client's series among it, the scrape keeps the thin pool's, the volume
#: group's, and the count of the driver's requests to the API server, which says
#: whether the first two still move (`rules.DRIVER_REQUESTS`).
TOPOLVM_NODE_ENDPOINT: Mapping[str, Any] = {
    'port': 'metrics',
    'honorLabels': True,
    'relabelConfigs': [
        {'sourceLabels': ['__meta_kubernetes_pod_node_name'], 'targetLabel': 'node'},
        {'targetLabel': 'job', 'replacement': TOPOLVM_NODE_JOB},
    ],
    'metricRelabelConfigs': [
        {
            'action': 'keep',
            'sourceLabels': ['__name__'],
            'regex': f'topolvm_(thinpool|volumegroup)_.+|{rules.DRIVER_REQUESTS}',
        }
    ],
}


class Monitoring(Component, pulumi_type='kluster:monitoring:Monitoring'):
    """The VictoriaMetrics stack and metrics-server, the history and log stores, the log agents, the rules, the receiver and the scrape objects.

    The scrape objects are Cilium's, etcd's, TopoLVM's and the homelab
    host's, and those of the component's own programs. The stores' keys are a
    Secret beside the stack, declared ahead of it, since each vmsingle mounts
    it.

    `writer_key` is the ciphertext the stack's configuration holds for the
    namespace's writer key on the backup bucket. `history_image`,
    `backup_image`, `restore_image`, `bucket_image` and `snapshot_image` are
    the pins the history store, `vmbackup`, `vmrestore`, the bucket's client
    and the steps that take and delete a backup's snapshot run, and
    `logs_image` and `logs_agent_image` the pins the log store and its
    agents run. `logs_datasource_image` is the pin of Grafana's data source for
    the log store, a volume of Grafana's pod, and `grafana_image` the pin
    Grafana itself runs in place of the chart's (`grafana`).

    `after` is what the stack is installed behind: Cilium, and the sealing
    controller, whose chart defines the receiver's SealedSecret. It is stated
    on the children rather than left to the component's own `depends_on`,
    which Pulumi does not push down to a component's children.

    `alert_webhook` is the ciphertext the stack's configuration holds for
    `conventions.sealed.ALERT_WEBHOOK`, and `github_alerts_key` the one it
    holds for `conventions.sealed.GITHUB_ALERTS_KEY`, which the issue
    receiver and its commenter read. `issue_receiver_image` is the pin the
    issue receiver runs, and `github_sdk_image` the pin the commenter runs.

    `backup_sizes_image` is the pin the backup-sizes reader runs
    (`backup_sizes`).

    `kubeconfig_expiry` is the `NotAfter` of the client certificate in the
    stack's copy of the cluster-admin kubeconfig, declassified, from which
    `KubeconfigCopyExpiring` is built (`rules.kubeconfig_copy`).

    The pull of OCI's volume and VNIC series is declared from
    `oci_metrics_key`, the ciphertext the stack's configuration holds for
    `conventions.sealed.OCI_METRICS`; `volume_ids`, `physical`'s `volume_ids`
    output, read through `kluster.lib.stack_volumes`; and `vnic_ids`, its
    `vnic_ids` output, read through `kluster.lib.stack_vnics`.
    `oci_sdk_image` is the pin it runs, and the pin the state backend's
    certificate check and checkpoint reading and the nodes' disk check run.
    `dumps_image` is the pin the state backend's dump-age check runs, rclone's.

    `freshness_key` is the ciphertext the stack's configuration holds for
    `conventions.sealed.B2_FRESHNESS_DUMPS`, which the dump-age check reads,
    and `address_reader_key` the one it holds for
    `conventions.sealed.OCI_ADDRESS_READER`, which the checkpoint reading
    reads.

    `routes` is Grafana's roll of route rows, which may be empty, and
    `fronts` what the program read for `expose`: each row's route forwards
    to Grafana's Service, and Grafana answers at the row's name (`grafana`).
    A row's route attaches through the namespace's route label, which the
    namespace carries only while the roll holds a row. `client` is Grafana's
    client of the portal, or none: handed none, Grafana configures no sign-in
    and the component declares no Secret for one.
    """

    def __init__(
        self,
        name: str,
        *,
        stack_chart: ChartPin,
        metrics_server_chart: ChartPin,
        after: Sequence[pulumi.Resource],
        alert_webhook: Ciphertext,
        github_alerts_key: Ciphertext,
        issue_receiver_image: ImagePin,
        github_sdk_image: ImagePin,
        backup_sizes_image: ImagePin,
        kubeconfig_expiry: pulumi.Output[dt.datetime],
        writer_key: Ciphertext,
        history_image: ImagePin,
        backup_image: ImagePin,
        restore_image: ImagePin,
        bucket_image: ImagePin,
        snapshot_image: ImagePin,
        logs_image: ImagePin,
        logs_agent_image: ImagePin,
        logs_datasource_image: ImagePin,
        grafana_image: ImagePin,
        oci_metrics_key: Ciphertext,
        volume_ids: pulumi.Output[dict[str, dict[str, str]]],
        vnic_ids: pulumi.Output[dict[str, str]],
        oci_sdk_image: ImagePin,
        dumps_image: ImagePin,
        freshness_key: Ciphertext,
        address_reader_key: Ciphertext,
        routes: Sequence[grafana.GrafanaRoute],
        fronts: InternetPoolMembers,
        client: grafana.PortalClient | None,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))
        recent, history = stores.stores(name, stack_chart.name)
        # Refused, naming what is wrong, before anything is declared.
        grafana_values = memory.merged(
            memory.merged(grafana.values(routes, client), grafana.plugin_values(logs_datasource_image)),
            grafana.image_values(grafana_image),
        )

        self.namespace = namespace(
            f'{name}-namespace',
            name=conventions.MONITORING_NAMESPACE,
            looser=LooserLevel(
                level=PodSecurity.PRIVILEGED,
                reason=(
                    "the node exporter reads the host's network, its PID namespace and its paths, and each log "
                    "agent, as root, the host's `/var/log` and `/var/lib` read-only and a directory of its own there"
                ),
            ),
            labels=dict(ROUTE_LABEL) if routes else None,
            opts=behind,
        )
        self.grafana_password = random.RandomPassword(
            f'{name}-grafana-password',
            # The shape the chart itself draws: forty letters and digits.
            length=40,
            special=False,
            opts=behind,
        )
        self.grafana_admin = k8s.core.v1.Secret(
            f'{name}-grafana-admin',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            immutable=True,
            string_data={GRAFANA_USER_KEY: GRAFANA_ADMIN_USER, GRAFANA_PASSWORD_KEY: self.grafana_password.result},
            opts=self.child_opts(),
        )
        # A caller passes a key as the form value `authKey`, in a query or a
        # url-encoded body, so a key holds nothing that would need escaping.
        keys = {
            flag: random.RandomPassword(f'{name}-{flag}', length=48, special=False, opts=behind) for flag in AUTH_KEYS
        }
        self.auth_keys = k8s.core.v1.Secret(
            f'{name}-auth-keys',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=AUTH_KEYS_SECRET, namespace=self.namespace.metadata.name),
            string_data={flag: key.result for flag, key in keys.items()},
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        # Behind the sealing controller, whose chart defines the kind, and the
        # namespace the key is sealed to.
        self.writer_key = sealed_value(
            f'{name}-writer-key',
            stores.WRITER_KEY,
            ciphertext=writer_key,
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )
        images = stores.Images(
            backup=str(backup_image),
            restore=str(restore_image),
            bucket=str(bucket_image),
            snapshot=str(snapshot_image),
        )
        self.shell = immutable_config_map(
            f'{name}-backup-shell',
            namespace=self.namespace.metadata.name,
            data=stores.SHELL,
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        # Behind the sealing controller, whose chart defines the kind, and the
        # namespace the values are sealed to; declared only for a client.
        self.grafana_client = (
            None
            if client is None
            else sealed_value(
                f'{name}-grafana-client',
                conventions.sealed.GRAFANA_CLIENT,
                ciphertext=client.values,
                opts=self.child_opts(depends_on=[*after, self.namespace]),
            )
        )
        self.chart = helm_chart(
            name,
            pin=stack_chart,
            namespace=self.namespace.metadata.name,
            values=memory.merged(
                stack_values(
                    name,
                    stack_chart,
                    restore=stores.restore_containers(recent, images=images),
                    grafana_values=grafana_values,
                    grafana_address=grafana.address(routes),
                ),
                # The credentials are the component's Secret, so that the chart
                # draws no password and renders no checksum of one. Its name
                # is generated, an Output, so it is laid over the values,
                # which are plain data.
                {
                    'grafana': {
                        'admin': {
                            'existingSecret': self.grafana_admin.metadata.name,
                            'userKey': GRAFANA_USER_KEY,
                            'passwordKey': GRAFANA_PASSWORD_KEY,
                        }
                    }
                },
            ),
            # Behind Grafana's Secrets, which its pod reads at start, and the
            # stores' keys, which vmsingle mounts and does not start without, and
            # the key the recent store's restore reads the bucket with.
            opts=self.child_opts(
                depends_on=[
                    *after,
                    self.grafana_admin,
                    *([] if self.grafana_client is None else [self.grafana_client]),
                    self.auth_keys,
                    self.writer_key,
                ]
            ),
        )
        if routes:
            expose(
                f'{name}-grafana',
                Exposure(routes=tuple(routes)),
                namespace=self.namespace.metadata.name,
                backend=grafana.backend(name),
                selector=None,
                fronts=fronts,
                opts=self.child_opts(depends_on=[self.chart]),
            )
        self.metrics_server = helm_chart(
            f'{name}-metrics-server',
            pin=metrics_server_chart,
            namespace=self.namespace.metadata.name,
            values=metrics_server_values(),
            opts=behind,
        )

        webhook = conventions.sealed.ALERT_WEBHOOK
        (webhook_id,) = webhook.keys
        # Behind the sealing controller, whose chart defines the kind, and
        # the namespace the value is sealed to.
        self.alert_webhook = sealed_value(
            f'{name}-webhook',
            webhook,
            ciphertext=alert_webhook,
            rendered={WEBHOOK_URL_KEY: webhook_url(f'{{{webhook_id}}}')},
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )

        # Behind the sealing controller, whose chart defines the kind, and
        # the namespace the key is sealed to.
        self.github_alerts_key = sealed_value(
            f'{name}-github-alerts-key',
            conventions.sealed.GITHUB_ALERTS_KEY,
            ciphertext=github_alerts_key,
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )
        # The receiver reads its templates at its start.
        self.issue_templates = immutable_config_map(
            f'{name}-{issues.NAME}',
            namespace=self.namespace.metadata.name,
            data={issues.TITLE_FILE: issues.TITLE_TEMPLATE, issues.BODY_FILE: issues.BODY_TEMPLATE},
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        # The commenter reads its program at its start.
        self.issue_commenter_program = immutable_config_map(
            f'{name}-{issues.NAME}-commenter',
            namespace=self.namespace.metadata.name,
            data={issues.PROGRAM_FILE: issues.PROGRAM},
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        issue_receiver = k8s.meta.v1.ObjectMetaArgs(name=issues.NAME, namespace=self.namespace.metadata.name)
        # Behind what its pod reads: the templates, the program and the key.
        self.issue_receiver = k8s.apps.v1.Deployment(
            f'{name}-{issues.NAME}',
            metadata=issue_receiver,
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(issues.LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(issues.LABELS)),
                    spec=issues.pod_spec(
                        image=issue_receiver_image,
                        commenter_image=github_sdk_image,
                        templates=self.issue_templates.metadata.name,
                        program=self.issue_commenter_program.metadata.name,
                        # The issue leg's check-in rewrites its standing issue, and is never commented.
                        excepted={rules.TIER_LABEL: Tier.HEARTBEAT.value},
                    ),
                ),
            ),
            opts=self.child_opts(
                depends_on=[self.issue_templates, self.issue_commenter_program, self.github_alerts_key]
            ),
        )
        self.issue_receiver_service = k8s.core.v1.Service(
            f'{name}-{issues.NAME}',
            metadata=issue_receiver,
            spec=issues.service_spec(),
            opts=self.child_opts(depends_on=[self.namespace]),
        )

        self._backup_sizes(name, image=backup_sizes_image, after=after)

        # Instances of the chart's definitions, so behind the chart. Declared
        # through `operator_objects`, while the type check cannot afford the
        # SDK for them.
        after_the_chart = self.child_opts(depends_on=[self.chart])
        self.receiver = operator_object(
            f'{name}-receiver',
            kind='VMAlertmanagerConfig',
            # The webhook's Secret is read in this object's own namespace.
            metadata=k8s.meta.v1.ObjectMetaArgs(name=RECEIVER, namespace=webhook.namespace),
            spec=receiver_spec(),
            opts=after_the_chart,
        )
        self.rules = operator_object(
            f'{name}-rules',
            kind='VMRule',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            spec={
                'groups': [
                    rules.rule_group_spec(group) for group in rules.rule_groups(scrape_jobs(name, stack_chart.name))
                ]
            },
            opts=after_the_chart,
        )
        self.kubeconfig_rules = operator_object(
            f'{name}-kubeconfig-rules',
            kind='VMRule',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            spec={
                'groups': kubeconfig_expiry.apply(lambda expiry: [rules.rule_group_spec(rules.kubeconfig_copy(expiry))])
            },
            opts=after_the_chart,
        )
        self.cilium_scrapes = [
            operator_object(
                f'{name}-{scrape.name}',
                kind='VMPodScrape',
                metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
                spec={
                    'selector': {'matchLabels': dict(scrape.selector)},
                    'namespaceSelector': {'matchNames': [conventions.CILIUM_NAMESPACE]},
                    'podMetricsEndpoints': [dict(endpoint) for endpoint in scrape.endpoints],
                },
                opts=after_the_chart,
            )
            for scrape in CILIUM_SCRAPES
        ]
        self.topolvm_scrape = operator_object(
            f'{name}-{TOPOLVM_NODE_JOB}-scrape',
            kind='VMPodScrape',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            spec={
                'selector': {'matchLabels': dict(TOPOLVM_NODE_LABELS)},
                'namespaceSelector': {'matchNames': [conventions.TOPOLVM_NAMESPACE]},
                'podMetricsEndpoints': [dict(TOPOLVM_NODE_ENDPOINT)],
            },
            opts=after_the_chart,
        )
        self.backup_sizes_scrape = operator_object(
            f'{name}-{backup_sizes.NAME}-scrape',
            kind='VMPodScrape',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            spec={
                'selector': {'matchLabels': dict(backup_sizes.LABELS)},
                'podMetricsEndpoints': [dict(backup_sizes.SCRAPE_ENDPOINT)],
            },
            opts=after_the_chart,
        )
        self.worker_gua_sync_scrape = operator_object(
            f'{name}-{worker_gua_sync.NAME}-scrape',
            kind='VMPodScrape',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            spec={
                'selector': {'matchLabels': dict(worker_gua_sync.LABELS)},
                'namespaceSelector': {'matchNames': [conventions.WORKER_GUA_SYNC_NAMESPACE]},
                'podMetricsEndpoints': [dict(worker_gua_sync.SCRAPE_ENDPOINT)],
            },
            opts=after_the_chart,
        )
        self.issue_receiver_scrape = operator_object(
            f'{name}-{issues.NAME}-scrape',
            kind='VMPodScrape',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            spec={
                'selector': {'matchLabels': dict(issues.LABELS)},
                'podMetricsEndpoints': [dict(issues.SCRAPE_ENDPOINT)],
            },
            opts=after_the_chart,
        )
        self.etcd_scrape = operator_object(
            f'{name}-etcd',
            kind='VMNodeScrape',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            spec=etcd_scrape_spec(),
            opts=after_the_chart,
        )
        self.homelab_host_scrape = operator_object(
            f'{name}-{homelab_host.JOB}-scrape',
            kind='VMStaticScrape',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=self.namespace.metadata.name),
            spec=homelab_host.scrape_spec(),
            opts=after_the_chart,
        )
        self.dashboard = k8s.core.v1.ConfigMap(
            f'{name}-dashboard',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=dashboard.CONFIGMAP,
                namespace=self.namespace.metadata.name,
                labels=dict([SIDECAR_LABEL]),
            ),
            data={dashboard.FILE: json.dumps(dashboard.model(conventions.HISTORY_STORE), indent=1)},
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        self.history = operator_object(
            f'{name}-history',
            kind='VMSingle',
            # Named, since vmagent's remote write and Grafana's datasource
            # address the Service the operator names after it.
            metadata=k8s.meta.v1.ObjectMetaArgs(name=history.vmsingle, namespace=self.namespace.metadata.name),
            spec=marked_spec(
                stack_chart,
                history_store_spec(
                    image=history_image,
                    restore=stores.restore_containers(history, images=images),
                ),
            ),
            opts=self.child_opts(depends_on=[self.chart, self.auth_keys, self.writer_key]),
        )
        self.backups = [
            k8s.batch.v1.CronJob(
                f'{name}-{store.backup.cronjob}',
                metadata=k8s.meta.v1.ObjectMetaArgs(name=store.backup.cronjob, namespace=self.namespace.metadata.name),
                spec=_backup_cronjob(store, images=images, shell=self.shell.metadata.name),
                opts=self.child_opts(depends_on=[self.chart, self.history, self.shell, self.writer_key]),
            )
            for store in (recent, history)
        ]

        self.log_store = operator_object(
            f'{name}-{logs.NAME}',
            kind='VLSingle',
            # Named, since the policy selects its pods by the name, and a
            # reader addresses the Service the operator names after it.
            metadata=k8s.meta.v1.ObjectMetaArgs(name=logs.NAME, namespace=self.namespace.metadata.name),
            spec=marked_spec(stack_chart, logs.store_spec(image=logs_image)),
            opts=after_the_chart,
        )
        self.log_agents = operator_object(
            f'{name}-{logs.NAME}-agents',
            kind='VLAgent',
            # Named, since the operator names the agents' DaemonSet after it.
            metadata=k8s.meta.v1.ObjectMetaArgs(name=logs.NAME, namespace=self.namespace.metadata.name),
            spec=marked_spec(stack_chart, logs.agent_spec(image=logs_agent_image)),
            opts=after_the_chart,
        )
        # Behind Cilium, whose chart defines the kind, and the namespace.
        self.log_store_policy = crds.cilium.v2.CiliumNetworkPolicy(
            f'{name}-{logs.NAME}-policy',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=logs.WORKLOAD, namespace=self.namespace.metadata.name),
            spec=logs.policy_spec(readers=[node_disks.READER, grafana.READER]),
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )

        # Behind the sealing controller, whose chart defines the kind, and the
        # namespace the key is sealed to.
        self.metrics_reader_key = sealed_value(
            f'{name}-oci-metrics',
            conventions.sealed.OCI_METRICS,
            ciphertext=oci_metrics_key,
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )
        compartment = conventions.OCI_TENANCY.compartments[conventions.PHYSICAL].require()
        importer = stores.vmagent_url(name, stack_chart.name)
        settings = volume_ids.apply(
            lambda volumes: vnic_ids.apply(
                lambda vnics: oci_metrics.settings(
                    oci_metrics.targets(
                        volumes,
                        vnics,
                        nodes=conventions.CLOUD_NODES,
                        boot_volume=conventions.BOOT_VOLUME,
                        node_volumes=conventions.NODE_VOLUMES,
                    ),
                    compartment=compartment,
                    history=history.url,
                    importer=importer,
                )
            )
        )
        self.oci_pull_program = immutable_config_map(
            f'{name}-oci-pull',
            namespace=self.namespace.metadata.name,
            data={oci_metrics.PROGRAM_FILE: oci_metrics.PROGRAM, oci_metrics.SETTINGS_FILE: settings},
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        # Behind the stores it writes to, and what its pod mounts.
        self.oci_pull = k8s.batch.v1.CronJob(
            f'{name}-{schedule.OCI_METRICS_PULL.cronjob}',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=schedule.OCI_METRICS_PULL.cronjob, namespace=self.namespace.metadata.name
            ),
            spec=oci_metrics.cronjob_spec(
                image=oci_sdk_image, program=self.oci_pull_program.metadata.name, constraints=UNCONSTRAINED
            ),
            opts=self.child_opts(depends_on=[self.chart, self.history, self.oci_pull_program, self.metrics_reader_key]),
        )

        self.state_backend_checks = immutable_config_map(
            f'{name}-state-backend-checks',
            namespace=self.namespace.metadata.name,
            data=state_backend.checks_files(),
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        # Behind what its pod mounts.
        self.state_backend_certificate = k8s.batch.v1.CronJob(
            f'{name}-{schedule.STATE_BACKEND_CERTIFICATE.cronjob}',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=schedule.STATE_BACKEND_CERTIFICATE.cronjob, namespace=self.namespace.metadata.name
            ),
            spec=state_backend.certificate_cronjob_spec(
                image=oci_sdk_image, checks=self.state_backend_checks.metadata.name, constraints=UNCONSTRAINED
            ),
            opts=self.child_opts(depends_on=[self.state_backend_checks]),
        )
        # Behind the sealing controller, whose chart defines the kind, and the
        # namespace the key is sealed to.
        self.freshness_key = sealed_value(
            f'{name}-b2-freshness-dumps',
            conventions.sealed.B2_FRESHNESS_DUMPS,
            ciphertext=freshness_key,
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )
        # Behind what its pod reads: the script's ConfigMap and the key.
        self.state_backend_dumps = k8s.batch.v1.CronJob(
            f'{name}-{schedule.STATE_BACKEND_DUMPS.cronjob}',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=schedule.STATE_BACKEND_DUMPS.cronjob, namespace=self.namespace.metadata.name
            ),
            spec=state_backend.dumps_cronjob_spec(
                image=dumps_image, checks=self.state_backend_checks.metadata.name, constraints=UNCONSTRAINED
            ),
            opts=self.child_opts(depends_on=[self.state_backend_checks, self.freshness_key]),
        )
        # Behind the sealing controller, whose chart defines the kind, and the
        # namespace the key is sealed to.
        self.address_reader_key = sealed_value(
            f'{name}-oci-address-reader',
            conventions.sealed.OCI_ADDRESS_READER,
            ciphertext=address_reader_key,
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )
        # Behind what its pod mounts: the program's ConfigMap and the key.
        self.state_backend_checkpoint = k8s.batch.v1.CronJob(
            f'{name}-{schedule.STATE_BACKEND_CHECKPOINT.cronjob}',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=schedule.STATE_BACKEND_CHECKPOINT.cronjob, namespace=self.namespace.metadata.name
            ),
            spec=state_backend.checkpoint_cronjob_spec(
                image=oci_sdk_image, checks=self.state_backend_checks.metadata.name, constraints=UNCONSTRAINED
            ),
            opts=self.child_opts(depends_on=[self.state_backend_checks, self.address_reader_key]),
        )

        self.node_disk_program = immutable_config_map(
            f'{name}-{schedule.NODE_DISK_CHECK.cronjob}',
            namespace=self.namespace.metadata.name,
            data=node_disks.files(),
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        # Behind the store it asks, the policy that admits it there, and what its pod mounts.
        self.node_disk_check = k8s.batch.v1.CronJob(
            f'{name}-{schedule.NODE_DISK_CHECK.cronjob}',
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=schedule.NODE_DISK_CHECK.cronjob, namespace=self.namespace.metadata.name
            ),
            spec=node_disks.cronjob_spec(
                image=oci_sdk_image, program=self.node_disk_program.metadata.name, constraints=UNCONSTRAINED
            ),
            opts=self.child_opts(depends_on=[self.log_store, self.log_store_policy, self.node_disk_program]),
        )

        self.register_outputs({})

    def _backup_sizes(self, name: str, *, image: ImagePin, after: Sequence[pulumi.Resource]) -> None:
        """The backup-sizes reader: its program, its service account and its grant, its Deployment and its policy."""
        namespace = self.namespace.metadata.name
        reader = k8s.meta.v1.ObjectMetaArgs(name=backup_sizes.NAME, namespace=namespace)
        self.backup_sizes_program = immutable_config_map(
            f'{name}-{backup_sizes.NAME}',
            namespace=namespace,
            data={backup_sizes.PROGRAM_FILE: backup_sizes.PROGRAM},
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        self.backup_sizes_account = k8s.core.v1.ServiceAccount(
            f'{name}-{backup_sizes.NAME}',
            metadata=reader,
            opts=self.child_opts(depends_on=[self.namespace]),
        )
        self.backup_sizes_role = k8s.rbac.v1.ClusterRole(
            f'{name}-{backup_sizes.NAME}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=backup_sizes.NAME),
            rules=backup_sizes.role_rules(),
            opts=self.child_opts(depends_on=list(after)),
        )
        self.backup_sizes_binding = k8s.rbac.v1.ClusterRoleBinding(
            f'{name}-{backup_sizes.NAME}',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=backup_sizes.NAME),
            role_ref=k8s.rbac.v1.RoleRefArgs(
                api_group='rbac.authorization.k8s.io', kind='ClusterRole', name=self.backup_sizes_role.metadata.name
            ),
            subjects=[k8s.rbac.v1.SubjectArgs(kind='ServiceAccount', name=backup_sizes.NAME, namespace=namespace)],
            opts=self.child_opts(depends_on=[self.backup_sizes_account]),
        )
        # Behind what its pod reads: the program, and the grant its account lists the sources under.
        self.backup_sizes = k8s.apps.v1.Deployment(
            f'{name}-{backup_sizes.NAME}',
            metadata=reader,
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(backup_sizes.LABELS)),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(backup_sizes.LABELS)),
                    spec=backup_sizes.pod_spec(image=image, program=self.backup_sizes_program.metadata.name),
                ),
            ),
            opts=self.child_opts(depends_on=[self.backup_sizes_program, self.backup_sizes_binding]),
        )
        # Behind Cilium, whose chart defines the kind, and the namespace.
        self.backup_sizes_policy = crds.cilium.v2.CiliumNetworkPolicy(
            f'{name}-{backup_sizes.NAME}-policy',
            metadata=reader,
            spec=backup_sizes.policy_spec(),
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )


def _backup_cronjob(store: Store, *, images: stores.Images, shell: pulumi.Input[str]) -> k8s.batch.v1.CronJobSpecArgs:
    """The store's backup every hour at its minute, one run at a time, cut off before the next is due.

    `shell` is the name of the ConfigMap holding its scripts. A failed run is
    left to the next hour's. A run that hangs is cut off at its row's deadline
    (`Store.backup`), which `Forbid` would otherwise let hold every later run
    back.
    """
    return k8s.batch.v1.CronJobSpecArgs(
        schedule=store.schedule,
        concurrency_policy='Forbid',
        job_template=k8s.batch.v1.JobTemplateSpecArgs(
            spec=k8s.batch.v1.JobSpecArgs(
                backoff_limit=0,
                active_deadline_seconds=int(store.backup.deadline.total_seconds()),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    spec=stores.backup_pod(
                        store,
                        images=images,
                        shell=shell,
                        snapshot_key=(AUTH_KEYS_SECRET, 'snapshotAuthKey'),
                    ),
                ),
            ),
        ),
    )


def history_store_spec(*, image: ImagePin, restore: Sequence[Mapping[str, Any]]) -> dict[str, object]:
    """The history store's vmsingle: its pinned release, its retention, in the blockio class, its own memory and claim, the keys.

    The release is pinned by the component, since the operator otherwise runs
    a vmsingle at its own default rather than at the chart's; a tag carrying
    the digest is pulled as tag and digest (`Image.Reference`,
    `api/operator/v1beta1/vmextra_types.go` L1738-1743 at operator v0.74.0).
    `restore` holds its restore containers.
    """
    return {
        'image': {'repository': image.repository, 'tag': f'{image.tag}@{image.digest}'},
        'retentionPeriod': conventions.duration(conventions.HISTORY_RETENTION),
        **stores.store_pod(),
        'resources': memory.HISTORY_STORE.resources.rendered(),
        'storage': {
            'storageClassName': conventions.SC_LOCAL,
            'accessModes': ['ReadWriteOnce'],
            'resources': {'requests': {'storage': HISTORY_SIZE}},
        },
        **_store_keys(),
        **_restore(restore),
    }


def etcd_scrape_spec() -> dict[str, object]:
    """The node scrape of etcd's metrics listener: each control plane, on `conventions.ETCD_METRICS_PORT`, over plain HTTP.

    The control planes are the nodes carrying `CONTROL_PLANE_LABEL`, selected
    by its presence: Talos gives it an empty value, and the operator turns a
    `matchLabels` entry into a relabeling that keeps a target whose label
    matches the value, which an absent label, read as empty, does too.
    vmagent is held at the home site (`VMAGENT_CONSTRAINTS`), where no
    control plane is, so its request reaches each listener over KubeSpan,
    which the node firewall accepts ahead of every rule. A scraper on a
    control plane would not reach its own node's listener: that call arrives
    from its pod address on the pod's device, and no opening names the port
    (declarative/physical.md §2).
    """
    return {
        'selector': {'matchExpressions': [{'key': conventions.CONTROL_PLANE_LABEL, 'operator': 'Exists'}]},
        'port': str(conventions.ETCD_METRICS_PORT),
        'path': '/metrics',
        'scheme': 'http',
        'relabelConfigs': [{'targetLabel': 'job', 'replacement': ETCD_JOB}],
        'metricRelabelConfigs': [{'action': 'drop', 'sourceLabels': ['__name__'], 'regex': '|'.join(ETCD_DROPPED)}],
    }


#: The key of the webhook's Secret that holds the URL alertmanager posts to,
#: which the SealedSecret renders around the sealed id.
WEBHOOK_URL_KEY = 'url'


def webhook_url(webhook_id: str) -> str:
    """The URL of Home Assistant's webhook `webhook_id`, at Home Assistant's own address.

    Its one caller passes the format field `'{id}'`, so what it returns there
    is the form `sealed_value` renders: the convention's values spliced
    around that field, which the controller fills with the decrypted id.

    A direct post, at the IPv4 address `conventions.HOME_ASSISTANT` holds --
    the one the gateway's rules for Home Assistant follow too -- rather than at
    its name, which answers with the cluster's media gateway, and over neither
    the cluster's relay nor the overlay (operations.md §4). No cloud node
    reaches it, which is why Alertmanager is held at home
    (`ALERTMANAGER_CONSTRAINTS`).
    """
    return (
        f'http://{conventions.HOME_ASSISTANT.v4}:{conventions.HOME_ASSISTANT_PORT}'
        f'{conventions.HOME_ASSISTANT_WEBHOOK_PATH}{webhook_id}'
    )


def _check_in(alert: rules.AlertRule, repeat: dt.timedelta) -> dict[str, object]:
    """A check-in's repeat: sent at once and repeated every `repeat`, well inside what reads it.

    alertmanager sends a repeat on the first group interval after the repeat
    interval has passed.
    """
    return {
        'group_wait': '0s',
        'group_interval': conventions.duration(HEARTBEAT_GROUP_INTERVAL),
        'repeat_interval': conventions.duration(repeat),
        'matchers': [f'alertname="{alert.alert}"'],
    }


def receiver_spec() -> dict[str, object]:
    """alertmanager's two receivers and its routes: by tier, every alert neither `urgent` nor a check-in to the issue receiver.

    Each alert reaches one receiver, the first route that matches it, tried
    in order (cluster/architecture.md §4.3):

    1.  The cluster's check-in goes to Home Assistant, whose timer it
        restarts, on a short repeat.
    2.  An `urgent` alert goes to Home Assistant, which pushes it.
    3.  The issue leg's check-in goes to the issue receiver, on a shorter
        repeat, which rewrites its standing issue each time.
    4.  Every other alert goes to the issue receiver, one notification per
        alert, grouped by every label, so each alert is one issue. This is the
        issue leg, and also the top route's own receiver, so an alert of a
        tier no route names lands as an issue rather than nowhere.

    So Home Assistant is sent the cluster's check-in and `urgent` alerts
    alone, and its routes group by the alert's name, as its intake reads
    them. The webhook's URL is read from `conventions.sealed.ALERT_WEBHOOK`'s
    Secret (`url_secret`), where its SealedSecret renders it around the
    sealed id, so the id is in no rendered configuration; the issue
    receiver's is its Service's, which carries no credential. Both receivers
    are sent resolutions: Home Assistant withdraws an alert's notification
    when it resolves, and the issue receiver marks its issue resolved
    (operations.md §4).
    """
    webhook = conventions.sealed.ALERT_WEBHOOK
    by_name = ['alertname']
    return {
        'receivers': [
            {
                'name': RECEIVER,
                'webhook_configs': [
                    {'url_secret': {'name': webhook.name, 'key': WEBHOOK_URL_KEY}, 'send_resolved': True},
                ],
            },
            {
                'name': ISSUE_RECEIVER,
                'webhook_configs': [{'url': issues.webhook_url(), 'send_resolved': True}],
            },
        ],
        'route': {
            'receiver': ISSUE_RECEIVER,
            'group_by': ['...'],
            'routes': [
                {'receiver': RECEIVER, 'group_by': by_name, **_check_in(rules.HEARTBEAT, rules.HEARTBEAT_REPEAT)},
                {
                    'receiver': RECEIVER,
                    'group_by': by_name,
                    'matchers': [f'{rules.TIER_LABEL}="{Tier.URGENT.value}"'],
                },
                {'receiver': ISSUE_RECEIVER, **_check_in(rules.ISSUE_LEG_CHECK_IN, rules.ISSUE_LEG_REPEAT)},
                # The issue leg.
                {'receiver': ISSUE_RECEIVER},
            ],
        },
    }
