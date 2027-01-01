# Declarative Design: Workloads (the `apps` Stack)

The per-app pattern: one Python component per application, declaring everything
the app needs — workload, storage, exposure, DNS, secrets, backups, placement —
so that "deploy an app" is one reviewable diff in one place. This is the top
stack of [README.md](README.md) §1 and the home of ~80–90% of all future
changes.

> **Status**: designed 2026-08-22. The shapes this document describes
> are the application base's (`kluster.components.apps`). Each
> application's component merges unwired and is wired into the `apps`
> program by its land (§1), so which applications the program declares
> is its wiring, `kluster.stacks.apps`.

## 1. The component contract

Every app is a `Component` subclass (putils, RFC-001) that owns:

| Concern | Declared as | Governed by |
| --- | --- | --- |
| Namespace | created by the component (never shared) with `application_namespace` (`kluster.lib.k8s`), which enforces its level and gives it `conventions.routes.ROUTE_LABEL`, the label the Gateways admit routes from; a namespace with no route carries it too | README.md §1, cluster-infra.md §2 |
| Workload | Deployment/StatefulSet with **honest requests/limits** — every pod carries a CPU limit and a memory limit, since the scheduler may place any pod on a cloud node, where etcd shares the cores (nodes.md §1.1); requests are what the pod runs at, and the scheduler fits the requests of a control plane's pods into the allocatable its reservation leaves (nodes.md §1.1); each container's figures are built from `Resources` (`kluster.lib.k8s`) on a basis, which is the evidence. Only a reading on this cluster holds a limit: a measured basis states the container's own peaks here, the limits they were read under and the node classes they were read on (nodes.md §4.4), and holds a limit it was read under and did not run into, and no other: `Resources` refuses any other limit — one under its peak, one moved from where it was read, or one its reading ran into — unless the limit gives the reason it stands, and refuses a reason on a limit its reading holds. A measured basis also states the container's start, from its process starting to its first healthy answer, which a running reading says nothing of: a start faults in the pages of the container's binary, which the kernel charges to the container, and under a memory limit that binary and the start's heap do not fit in, the start reads its binary back from disk at the cost of CPU its CPU limit throttles, so a container that runs within its limits can fail every start under them and loop once it restarts. The start's memory is read on a start whose binary the page cache does not hold, or bounded by the binary's size beside the peak of the heap over a start; its time is read under a CPU limit on the node classes it names, and holds on those alone, as any CPU reading does, against the window its probes allow, until a liveness or startup probe kills it or, under a readiness probe alone, until its Deployment's progress deadline. `Resources` refuses a memory limit the start's peak reaches 95 % of or whose threshold it reaches (`Memory.threshold`, below), where the kernel already reclaims the binary's pages, and a CPU limit below the one the start was read under or one it answered past its window under, whatever reason the limit gives; a container no probe watches says so in the start's place (`Unprobed`). Until a container has run here, its figures are an estimate, said to be one; one the legacy cluster also runs cites the legacy declaration's requests and limits and its 30-day peaks, each CPU peak naming its node, homelab or VPS, as a reference for the shape of its need, not as numbers to carry over, the two clusters differing in node CPU architecture and in the workloads themselves. Its wave's soak end replaces either with a measured basis (cluster/migration.md §0 rule 7). A memory limit is argued by the threshold under it (`Memory.threshold`), its request and nine tenths of what lies between the two, from which the kernel slows the container (physical.md §2): the peak of the container's own memory fits under the threshold, since the kernel all but stops a container whose own memory stays above it. A working set counts page cache, which the kernel reclaims first, so the reason of a limit whose threshold it reached says whether the container's own memory was above the threshold or its cache was (nodes.md §4.4). A peak at its limit or its threshold, or a container killed or throttled there, ran into its limit, which is then no evidence of its need: the limit goes above it, or the declaration argues why what the limit cut is not a need of the container's, and either is read again. Requests are sized from evidence, not idle numbers (the JuiceFS-sidecar lesson, storage.md §6) | nodes.md §§1, 4.4 |
| Start | **New rule:** a pod whose server exits, fails or stays broken at its start without its database, another server in its namespace or the portal names each with `starts_after` (`kluster.components.apps.startup`), as the object that declares it: the `Database` that `database` returns (§4), a `Store`, which is that server's Service with the Deployment behind it, or the `SignInPortal` the program hands the component, which is the portal's `Issuer` with the portal's Deployment. The pod gets one of its `initContainers` for each, named `wait-` and the workload it waits for, or a database's Service, which ends once that is ready at the address the server dials, and which runs at every start of a pod. A database or a server in the namespace is ready when it takes a connection there, and the portal when it serves its discovery document there, since the Gateway in front of it takes a connection for a portal that is down too. What the server dials later, or waits for by itself, is not named, since a wait would make that thing's outage this application's. A server that tries again only after a long interval is broken at its start: seedwatch, whose first pass asks the torrent server for its torrents and whose next is an hour later. **An apply that rolls a need and what waits for it rolls the need first.** The wait's name is read off the need's Deployment, so what holds the pod depends on that Deployment in the program, and is written once its rollout is done. Where the need does not come up in the ten minutes the provider gives a rollout, the apply fails, and what waits for it is left as it was, or not yet made. A need's Deployment given another selector is deleted and made again, and so is each Deployment that waits for it: deleted ahead of the need and made once the need is up, so an apply in which the need does not come up leaves them away. One given another name or namespace is made before the old one is deleted, and nothing that waits for it is deleted. A `Database` orders nothing in an apply, since the provider does not wait for a `Cluster` | style/pulumi.md, "Runtime behavior belongs to the runtime" and "What one apply rolls, the program orders as well"; operations.md §13.3 |
| Storage | by the two-axis selection in §2 (performance × persistence; fixed assets → NAS/object), through `claim`, `nas_claim` and `node_volume_claim` on the application base (`kluster.components.apps.storage`) | §2, storage.md §2 |
| Backup | the `retention` every `claim` takes: a **retention class**, never an ad-hoc schedule, or `off` with its reason (§3) | §3, storage.md §3.1 |
| Exposure | the component receives its application's `Exposure`, its row of `conventions.routes.EXPOSURES`, and makes one call, `expose(exposure)` (`kluster.components.apps.exposure`, which the application base re-exports), with the Service its routes forward to, and one for each part of a row, the pods its raw ports select and the fronts the `apps` program read (dns.md §5). Per `Route`, one `HTTPRoute` for each Gateway its fields set (`route`, in the same module); the gate is a field of the row, whichever way its name is published, and puts the ExternalAuth filter → Authelia on every one of its routes but a home side whose row says why it is open (dns.md §5, and cluster-infra.md §2, which holds the gate's Cilium floor); a row that names its `paths` is answered at those, each matched whole, and at its `parts`, and nowhere else, on every one of its routes; a gated row's application is not handed the password that a client signed in at the gate with (dns.md §5); every route that forwards a request without a gate removes the portal's identity headers from it; `media` on the row is the explicit "IoT may reach this" decision, recorded on the row rather than at a call site (jellyfin; physical/gateway.md §4.2). A `Passthrough` row is refused by name: Cilium drops a passthrough listener together with the zone's wildcard listener on the same port (cluster-infra.md §2). Per `PortRedirect`, one `HTTPRoute` for each Gateway it sets, whose one rule is a `308` to the same name at a raw port of the exposure, with no backend and no gate: how a client that names a pod's own TLS with no port reaches its raw port (the discovery server, [Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)). Per `Port`, one shape whatever its fronts: a LoadBalancer Service for each Gateway it sets, at that front's addresses (with a `SiteForward` Service omitting `lbipam.cilium.io/ips` in Pulumi and emitting a per-namespace `Role`/`RoleBinding` on `<row.name>-internet` so `worker-gua-sync` owns its IPv4 and live IPv6 addresses via Server-Side Apply; cluster-infra.md §2), under the `Cluster` traffic policy every Service on a shared address takes (architecture.md §3.1) and with `allocateLoadBalancerNodePorts: false`, a home side at its Gateway's VIP under that Gateway's sharing key; the row's NLB listener, the site's forward and its pinhole are `physical`'s (physical.md §1); and one allow admitting the world on the port and its transports alone. A component merges unwired, and is wired into the `apps` program by its application's land (sources-of-truth.md §3), with the fronts the program read | architecture.md §3.6, dns.md §5 |
| DNS | `expose` declares, for each name the exposure publishes, one CNAME to the front its row is at, proxied exactly where its row is, by the identifier in the zone's row of `conventions.ZONES` (dns.md §5); the split-horizon rewrite a row implies is applied by the `dns` stack from the same declaration, not by this one (dns.md §3) | dns.md |
| Secrets | SealedSecret first choice, `template.data` pattern | cluster-infra.md §1.1 |
| Placement | the constraints a node fact forces or the component declares, through `Constraints` (`kluster.lib.k8s`), each built from the declaration that implies it: the home site, for a component that declares it keeps working while the uplink is down, and for a pod that mounts the NAS, reaches a home address, answers on the worker's own address or leaves by bulk egress, which the application base derives from what the component declares: the requirement, the device its exposure relays to, the reaches its namespace declares, a raw port the site forwards to the worker (`SiteForward`) and bulk egress through `declared_constraints` (`kluster.components.apps`), which takes the exposure and the namespace themselves, and the NAS through the claim (`NasClaim.constraints`), and for a pod whose work is right only over the uplink of a workload held there, which its component states with the reason (`at_home`) and a test holds to that workload's site: jellyfin's live TV source (`kluster.components.apps.jellyfin.iptv`), and for a pod in a user namespace of its own, which the worker alone admits (physical.md §2): a CI runner (§4); an architecture, where an image lacks one or a database's data directory was written on the other (§4); and a pod kept to one node by the device it requests, or by the volume it mounts once bound, stated with no affinity, since the scheduler reads the request and the volume from the pod itself (`kept`). An audience on `lan` holds nothing. A pod its `Constraints` hold or keep runs at the held priority, but for a CI runner, which takes none (§4), and one they hold at home stays on its node while the control plane cannot reach the node. Where a pod runs is the scheduler's, and an assumed placement lives in a plan alone (nodes.md §1.1) | architecture.md §1.1, §3.6 |
| GPU | a pod that uses the GPU states it through `components.gpu`'s request alone, `gpu_request`, one per namespace: a component hands the request to `pod` where that call writes the pod (§2), any other pod takes its `pod_fields`, the claims the pod names, and each container that uses the GPU takes its `resources`, which carry the claim that container consumes. Under the device plugin the request declares nothing, the pod names no claim, and each such container requests one `gpu.intel.com/i915`, as its request and as its limit. No component names the resource or the GPU's node, so what the GPU is requested as changes in `components.gpu` alone; what keeps the pod on the GPU's node is its hold (`GPU_HOLD`, under Placement). The plugin hands one GPU to several containers at once, up to its share cap, so a second pod that uses it starts beside the first rather than waiting for it. Availability of the node's allocatable GPU resource is watched by `NodeGpuUnavailable` (operations.md §11.1), and operations.md §11.2 gives the readings for confirming an application's work ran on the GPU | cluster-infra.md §1 item 7, operations.md §11 |
| Network policy | per-namespace default-deny + explicit allows, part of the component. `application_namespace` declares two policies. The default-deny: every pod in the namespace admits the namespace's own pods and the `ingress` entity, the identity of what a Gateway's Envoy forwards, and no other peer but the pod's own node, which Cilium admits whatever the policies say; another peer is admitted by a policy the component declares beside it, as `expose` does for a raw port's clients, and as the portal does for the gate's checks (`check_allow`): a Gateway's Envoy asks an external-auth server as its node, not as `ingress`, so from every node but the server's own the check arrives as `remote-node`, which the policy admits to the server's port alone. A raw port's allow admits the world, and a pod of the cluster is not the world: a pod that dials a raw port at an address one of its Services holds is answered on its own node and arrives as itself, and is admitted by an allow the serving component declares for that pod, as the discovery server's does for the syncthing instance that announces to it (`kluster.components.apps.stdiscosrv`). The scraper (`conventions.SCRAPER`) is admitted by the policy `scraped` declares beside the scrape, to the metrics port alone. That port is a listener apart from the application's own wherever the application offers one; where it offers none, admitting the scraper to the application's port is a reason on record in the component. The default-deny is on ingress alone. The egress block: deny rules alone, with default-deny off, which deny every pod private space outside the pod, Service and `lan` pool ranges and a node's listeners, the API's port among them, and leave the rest of its egress open, the balancer's public 6443 included; a reach (`Reach`) and the namespace's API clients (`ApiClients`) are its exceptions, declared on the namespace as below. Restricting egress to an allow-list is the component's: its first egress rule switches its pods to default-deny on egress, so that policy carries the allow to the cluster's DNS too wherever its pods resolve a name, and the block still applies beneath it, since a deny outranks every allow. An allow for what a pod reaches through a Gateway names the backend's pods and the port they listen on, and not the Gateway's address: Envoy takes the connection ahead of the pod's own policy, and holds that policy against the backend it picks (`kluster.components.apps.memhub`, which cites both) | architecture.md §4.1, cluster-infra.md §2 |
| Monitoring | an application's own metrics are scraped through one call, `scraped` (`kluster.components.apps.metrics`), which takes a `Metrics`: the job its series carry, the pods that serve them, the metrics port, and the alerts that read them. A scrape is declared with what reads it, alerts or readings (`kluster.lib.monitoring.readings`), and keeps only the metrics they read; a scrape read by no alert and no reading is refused, and so is an alert that reads another job. The call declares the scrape, the policy admitting the scraper (Network policy, above) and a `VMRule` holding the alerts and the scrape-target alert of their job, so the job they read is watched beside them, all in the application's namespace. An application whose readings are in its log rather than served by it is read by an exporter of its own that counts the log's lines, and **a series taken from a log matches a line from its first character through text the application itself wrote, and takes a label's value from that text or from a literal alone, from a log where no text a requester chose can open a line**: a line can carry text a requester chose, which a pattern matching anywhere in it would count as the application's own word, and a label taken from it would mint series without bound. The anchor holds only by that clause: an application that writes a requester's line break as it came lets the requester open a line of the requester's own, which an anchored pattern reads as the application's. The component says what makes the clause true of its application (hath's, `kluster.components.apps.hath`). A scrape target is a VictoriaMetrics scrape object, which vmagent reads wherever it is declared, with no label to select it by; a dashboard is a `ConfigMap` in the application's namespace under the `grafana_dashboard` label (`kluster.lib.monitoring.grafana.SIDECAR_LABEL`), which the monitoring stack's dashboard sidecar, which looks in every namespace, hands to Grafana. What a container writes to its output is in the log store, and a dashboard reads it by the data source of the same module | cluster-infra.md §1 |
| Objective | the class of each of its users, from the classes below, and any value its users need beyond the class's; each workload's class is its row of the table of objectives below. A route that holds a request open until there is news says so on its row of `conventions.routes.EXPOSURES` (`Answers`), and the front door's readings hold that route to its errors alone (`kluster.lib.monitoring.readings`) | cluster/migration.md §0 rule 6, cluster/nodes.md §1 |

What a component may **not** do: hostPort, hostNetwork, `externalIPs`
(architecture.md §6.6); `type: NodePort`, or a LoadBalancer Service
that allocates node ports — on a cloud node a raw Service's `NodePort` is
answered at the node's public address, ahead of its firewall
(cluster-infra.md §2);
cross-namespace reach-ins; unbudgeted sidecars;
cluster-scoped resources (those belong to `k8s-base` and go through its
closed-list rule), save the PersistentVolume of a `nas_claim` or a
`node_volume_claim`, which is bound to its claim by name and to no other
(§2).

Namespaces are created with **Pod Security `restricted` enforced** by
default — non-root, no added capabilities, RuntimeDefault seccomp
(part of containing third-party binaries on the combined CP+ingress
nodes, architecture.md §4.1). An exception is a declared component
parameter with the reason on record — the same discipline as
`off('<reason>')` (§2) — which `application_namespace` takes as its `looser`
argument, a `LooserLevel` carrying the reason. Today one holds one, the
CI runners', which is `privileged` beside a policy that refuses what they
do not need of it (§4).

An application's reach to private space outside the cluster, and a
pod's reach to the API's port on a node, are declared on its namespace
with the reason, and the base denies both otherwise (cluster-infra.md
§2). A reach names one address, a port and its transports, and is
refused where it is written unless the address is private space the
base denies (an address denied cluster-wide by `baseline` or
`deny-home-delegated-prefix` cannot be reopened by a reach); it opens
that port at that address and nothing beside it,
which is where physical/gateway.md §4.2 rule 3 leaves what a workload
may call at home.
A namespace whose pods call the API declares `api_clients`, and the pods
that call it carry `conventions.API_CLIENT_LABEL`; without the
declaration the label opens nothing, and a labelled pod reaches the API's
port on a node and no other port there. That deny holds the API's path
inside the cluster: the balancer publishes the same port at its public
IPv4, which a pod reaches as the internet does. What a pod gains at
either is what the roles bound to its account grant, and that the
balancer's port stays open to a pod is accepted (threat-model.md §4). The device relay declares its device as its
namespace's reach, and the database shape declares its instances and
its restore drill as API clients (rfc-008 §4.1, §4.3).

**New rule:** a namespace `conventions.BACKED_NAMESPACES` gives the
VolSync family admits API clients, whatever its component declares, for
the Job that releases each restored claim's image (cluster/storage.md
§3.1). `application_namespace` reads the census for it, since a Job that
cannot reach the API would leave the image standing with nothing to say
so.

A pod that sends mail through the cluster's relay carries
`conventions.MAIL_SENDER_LABEL`, which its own component puts on it: the
relay admits a pod carrying it, from any namespace, to its SMTP port
alone, and refuses a pod of another namespace without it
(`kluster.components.apps.exim`).

**A pod calls another application at that application's Service, by its
name in the cluster**, and the called application's component declares
the allow (Network policy, above). It calls by the public name where it
checks the name it dials. Today that is a client of the portal and a
resource server that takes its tokens (§4), whose calls go through the
Gateway and need no allow at the portal (dns.md §3), and the syncthing
instance, which announces to the discovery server's raw port.
A home-only name does not resolve in a pod: it has no
public record, and the cluster's DNS holds no rewrite. So a plugin of
jellyfin's that reads shoko, as `Shokofin` does, is pointed at
`shoko.shoko.svc` and takes an allow that shoko's component declares,
for the server's pods to its port (`kluster.components.apps.shoko.PORT`).

**A repair that the cluster applies by itself is a probe or a scheduled
job of the component that owns the workload**, declared beside the alert
that reports its signature. No runner takes repairs from alerts. A repair is
built only for a failure that a run has shown, or that the workload's source
states at its pin, and it is held to these:

-   **It acts on one signature, the workload's own account of its state**: a
    line that it wrote, matched as a series taken from a log is (Monitoring,
    above), or a record that it keeps.
-   **It restarts a container, or deletes a pod that its controller makes
    again, and nothing else.** It touches no claim, snapshot, database,
    scale, node or credential, and undoes no suspension.
-   **Its docstring names each state in which it does not act**, and its
    test runs the signature and each of those states on the pinned image.
-   **Its mechanism limits its rate**: the kubelet's back-off for a probe,
    and for a job its schedule and the time that its signature takes to come
    back. A repair that needs a longer pause than the back-off is a job.
-   **Each action is notified**, by a `routine` alert on the signature or by
    a run of the job that fails when it acts. An `urgent` alert on the same
    state is held for longer than one repair takes.

hath's liveness probe is such a repair (`kluster.components.apps.hath`),
and `HathStartFailed` is its notice. A liveness probe that asks a server
whether it answers is none, and is held to none of this.

**A workload's objective is named by who meets it**, and its class says
what that user needs. A requirement on the control plane, etcd or a disk
holds only as far as one of these needs it (cluster/nodes.md §1), and a
wave's gate judges them (cluster/migration.md §0 rule 6).

| Class | Who meets it | What it needs |
| --- | --- | --- |
| Interactive | a person waiting on a page, a sign-in or an app | the route answers at the front door without a spell of errors longer than 10 minutes, and without a second spell within 2 hours; a route of single requests and answers also answers within 1 s at the 99th percentile over 5 minutes, but for a spell past it of at most 10 minutes, at most once in any 2 hours |
| Retrying client | a device or a server that retries on its own | reachable within its retry interval: no loss longer than an hour |
| Scored by a third party | the network that scores the client | time online, with no outage longer than about an hour, and the network's test of its port answered while online |
| Durability and freshness | a restore, and the person who needs one | a backup no older than its period allows, a copy that is not empty, and a restore that works: the backup-freshness and scheduled-job families' bounds, a backup stale at one and a half periods (cluster/storage.md §5), and the backup-size family's, copies that read no file for longer than a day (operations.md §12.1) |
| Mail | a person waiting for a message | an accepted message reaches its recipient within 5 minutes |
| Alerting | the operator | an urgent alert reaches the phone within minutes |

-   **An error is a `5xx` other than `501`**, which an application
    answers to a call it does not implement, and which is no failure to
    serve.
-   **A route that holds a request open until there is news, or for as
    long as a transfer lasts, is held to its errors alone**: a latency taken per route at Envoy reads the
    held request. A row says so of its route
    (`conventions.routes.Answers`), and the census in
    `conventions.routes.EXPOSURES` is where such routes are found:
    matrix's client route and Home Assistant's `haos` are among them.
-   **Each objective is judged while the home uplink is up.** Every
    route but the blog's cloud replica crosses it, and the uplink's own
    availability is a reading of its own, not a requirement on the
    cluster.

**The workloads' objectives**, by who meets each. A workload that holds
data has a durability objective beside it.

| Workload | Its users | Class |
| --- | --- | --- |
| the portal and the gate's check (`auth`) | a person signing in, on the internet and at home; every request to a gated route; the OpenID Connect clients, each an application that signs its users in through it | Interactive, the gate's check within 1 s at the 99th percentile; its users and second factors, nightly |
| the mail relay | the portal's reset and enrollment mail, and the mail of the other applications that send it | Mail |
| the blog, at the apex and `www` | anonymous readers through Cloudflare; federation partners reading matrix's delegation files | Interactive; a publish shown within git-sync's period |
| splitpro | household members entering expenses through the portal | Interactive; its database by WAL archive, its receipts nightly |
| matrix | a person's client app; federation partners | Interactive for the client, held to its errors alone; Retrying for federation; its claim nightly |
| syncthing | devices on the peer port, at the balancer and the home VIP; a person at its interface behind the gate | Retrying for the devices; Interactive for the interface, held to its errors alone; its configuration nightly, its data on the NAS |
| the WebDAV server (`dav`) | a client syncing about every 90 seconds | Interactive |
| the discovery server | devices announcing themselves and looking each other up | Retrying |
| hath | the H@H network | Scored by a third party |
| golinks, spoolman's interface, Home Assistant through `haos`, the UPS card, thread-dashboard, the doors, Grafana, immich's browsing, jellyfin, shoko, seedwatch | a person | Interactive; immich's database by WAL archive |
| the torrents' page and the torrent server's API (`bt`) | a person, in a browser or in an app that calls the API; Home Assistant | Interactive, held to their errors alone, and seedwatch with them, whose Service is in the same namespace; the server's settings and resume data nightly, its payloads on the NAS, and the page keeps nothing |
| the memory service (`memory`) | an agent surface calling a tool for a person who waits on its answer | Interactive; its notes are on the NAS |
| the library (`library`) | a person outside the home, in a browser or a file client, whose copy of one film can take hours | Interactive, held to its errors alone; it holds no data, what it shares being on the NAS |
| emailproxy, immich's background upload, the printer, qbittorrent's peers | a client that retries: Home Assistant's mail integration and the host's jobs, the phone, the printer's host, the peers | Retrying |
| the CI runners (`runners`) | the neighboring project's jobs, each of which waits in GitHub's queue for a day at the most | Retrying; they hold no data |
| the backups | a restore | Durability: each database's WAL archive at its interval, the claims nightly, etcd's snapshot hourly (cluster/nodes.md §5), the metrics stores hourly |
| the alert chain | the operator | Alerting |

## 2. Choosing storage: two axes, then the data's character

The storage.md §2 classes are the *menu*; this is how a workload
chooses. Ask, in order:

**Axis 1 — does it need to persist?** State that is re-derivable
(caches, transcode scratch, ML model downloads) gets **a claim with no
backup**, or, where it need not outlive its pod, **an `emptyDir` or a
volume of `local` made with the pod** — but the
exemption is explicit: `claim` requires its `retention`, and an unbacked
claim takes `off('<reason>')`, which refuses an empty reason, so
"unbacked" is always a decision on record, never an omission.
Beware the false "cache": **hath's cache is not re-derivable** — it is
this client's slice of the globally distributed H@H archive, and must
be preserved (see the worked example).

**Axis 2 — what performance does it actually need?**

| Profile | Backing | Why |
| --- | --- | --- |
| Latency/fsync-sensitive: databases, app state stores, sync indexes | the node's own disk (`local`) | NAS adds network RTT + ZFS-over-JBOD latency to every fsync; DBs on NFS is a known failure mode |
| Sequential/streaming, read-mostly | NAS is fine | throughput is what ZFS+NFS is good at; latency hidden by streaming |
| Cold, rarely read | object storage | highest latency, cheapest, durable |

**Then the data's character decides among the survivors:**

-   **Working state** (small-to-medium, hot, mutated in place) →
    **`claim` under a retention class**, on `local`, backed up by VolSync
    and restored from its repository each time it is made
    (storage.md §3.1) — the default. If the app is a database, prefer
    **CNPG** (its replication + barman subsume the backup/mobility
    roles).
-   **Fixed assets** (large, append-mostly, immutable once written:
    media originals, photo masters, books, seeding payloads) → **NAS**
    when POSIX/streaming consumers live homelab-side, **object storage
    direct** when the app speaks S3 or the data is archival. Fixed
    assets never ride a claim on a node: they'd bloat VolSync repos and pin
    huge data to a node for no latency benefit.
-   **The leftovers** — needs POSIX RWX over object capacity — is the
    JuiceFS quarantine gate (storage.md §6), per app, in writing.

**A claim's pod writes in its component's `blockio` class.** A claim on a
node's shared disk is held to no site, and on a control plane the class
caps what the pod writes to the disk etcd shares (nodes.md §1.2). Every
pod of the workload that mounts the claim carries the class's annotation,
which `pod` writes; a mover carries none.

**A claim's root is its pod's group's, never its pod's own.** The pod
states its `fsGroup`, which the root opens to (storage.md §2), and a
user that is not root is not the root's owner, so it can neither own the
root nor change its mode. An application that must own a directory, or hold one at a
mode of its choosing, keeps it in a directory it creates inside its
claim, never at the claim's root.

**New rule: an application whose peers keep something of its count states,
in its component, what its first start on a restored claim does about
them.** A peer keeps how far it has read, such as a sync token, or which
numbers it has had, such as a message's ID. A restored application counts
on from its copy's value, under the identity its peers know, so a peer that
is ahead misses what falls in between, and nothing says so. A start that
does nothing about that is an answer too. What a person then does is
operations.md §3.8's. An application whose count is in a database is outside
the rule, since a database is recovered to its last archived segment.
Today's instances are syncthing and matrix.

**The calls.** The calls are on the application base, those that declare a
claim in `kluster.components.apps.storage` and the one that writes its pod
in `kluster.components.apps.pod`:

-   **`claim(resource_name, name, size, retention, *, namespace, uid,
    generation=0, protect=False)`** is the one call for a claim on a
    node that outlives its pod, of the class `local` and `size` GiB. A
    cache that lives as long as its pod and is too large for an `emptyDir` is a
    generic ephemeral volume of `local` in the pod instead (storage.md §2).
    `retention` is `backed(<class>, <key>, restore_as_of=None)`, a retention class (§3) with
    the namespace's writer key, or `off('<reason>')`, which emits the claim
    alone and takes no key, since `off` has no writer scope. The key is the
    ciphertext of the namespace's sealed writer key as the program read it,
    which a stack that does not hold it stops at (§3,
    `kluster.lib.k8s.sealed_ciphertext`). The class and the key are one value,
    so a claim under a class with no key, and one under `off` with a key, do
    not type-check. `uid` is the user the workload runs as, which every mover
    of the claim runs as too, so that it reads and writes the data as the
    workload does, and the `fsGroup` the workload's pod and the movers state,
    so that the claim's root is their one group's (storage.md §2).
    The returned `Claim` records what it asks of the pod that mounts it, its
    hold among them (`constraints`), which keeps the pod to the claim's node
    at the held priority. The call takes nothing of the workload's placement:
    a claim of `local` binds where its pod is placed, so it may stand beside a
    claim on the NAS or a node volume's. The generation is part of the claim's
    name, and raising it
    makes a new claim in place of the one before (storage.md §3.1). `protect`
    protects the claim, for precious data (storage.md §3.3). The caller's
    `opts` carries the dependency on the namespace, which `namespace` names as
    a plain string, since the repository's path is built from it.
-   **`AsOf(time, previous=0)`**, as the `restore_as_of` of `backed`,
    names the copy a backed claim starts from: the newest taken at or
    before `time`, or the `previous`-th before that one. Without it a
    claim starts from its repository's newest copy. `time` carries its
    zone, and a count cannot be written without one, since a count from
    the newest copy names another copy after the next backup. It is read
    when the claim is made and at no other time, so a claim that is bound
    starts from the copy only once it is made again (operations.md §3.8).
    Where the repository holds no such copy, the claim binds empty.
    **New rule:** `restore_as_of` is set for one making and dropped by
    the merge after it; while a claim carries one, every run of the
    program warns, naming the claim and the copy. A value left set
    restores that old copy at every later making, a lost node's included.
-   **`may_be_empty='<reason>'`**, the other option of `backed`, declares a
    claim whose empty copy is no finding (§3). An empty reason is refused.
-   **`nas_claim(resource_name, name, path, *, namespace, read_only,
    retention=None, cache=1)`** is a static PersistentVolume
    over `path` under the host's one export (`conventions.NAS_EXPORT`)
    and its claim, for data the cluster does not own, whose safety net is the
    source's own regime. Where that is not enough for a directory, a
    read-only claim over it takes `backed(<class>, <key>)`, with the archive
    bucket's sealed writer key, and is backed up there (§3), with `cache`
    the size of its mover's cache in GiB. The volume's
    node affinity is the home site's, which alone reaches the export
    (physical/homelab-host.md §5), so every pod that mounts it lands
    there, and states the home site itself (`NasClaim.constraints`), so
    that it is held there as a pod at home is. The export is one filesystem with no dataset boundary under
    it, so a new path needs no census and no change to the export.
-   **`node_volume_claim(resource_name, name, row, *, namespace)`** is a
    static PersistentVolume over the dataset of the node volume `row`
    (`conventions.NODE_VOLUMES`) and its claim, for data that outlives
    the cluster's record of it (storage.md §6). The row says where in
    the volume the dataset lies, and the application does not. It takes
    no retention, since nothing backs up what it holds. The volume's
    node affinity is the node volume's label
    (`conventions.NODE_VOLUME_LABEL`), so every pod that mounts it lands
    on the node carrying the row and selects no node, and states the
    node volume's hold (`NodeVolumeClaim.constraints`). The call makes
    no directory: the pod waits where the row's is not there.
-   **`pod(constraints, *, labels, volumes, containers, …)`** is the
    template of a pod that mounts a claim, so the claim, and not each
    component, decides what a pod that mounts it carries. `constraints`
    are what the component declares (§1, "Placement") and nothing of what
    the pod mounts, and `volumes` are what it mounts by name: a claim as
    its call returned it, a `ConfigMap`, or Kubernetes' own source for a
    Secret, an empty directory, an ephemeral volume or chosen keys of a
    `ConfigMap`. A claim's name does not type-check. The call adds:
    -   each claim's volume and its hold, and for a read-only NAS claim,
        the read-only flag on the volume and on every mount of it in
        `containers` and `init_containers`;
    -   the hold of the GPU, where the pod is handed the request of one;
    -   for a `Claim`, the user the pod runs as (`uid`), the `blockio`
        annotation, and, where the claim restores itself, the label its
        restore's mover finds the pod's node by, on the template and never
        in the workload's selector;
    -   the `fsGroup` of the user the pod runs as, and no service account
        token.

    A `Claim` decides the user its pod runs as, so a pod mounts one at
    most, and one that mounts none may name its `user`; the call refuses a
    second `Claim`, and a `user` beside one. A read-only `NasClaim`
    decides the read-only flag of every mount of it, so the call refuses a
    mount that sets `read_only` beside one, and any deferred mount input it
    cannot read at declaration time. The other fields of the pod's
    spec that it takes are passed on under the names `PodSpecArgs` gives
    them.

    **New rule:** a pod that mounts a claim is written by this call, so
    what the claim asks of the pod cannot be left out of it. Ruff refuses
    `PersistentVolumeClaimVolumeSourceArgs`, which mounts a claim by its
    name, but on a line that gives its reason (`pyproject.toml`): the
    call's own, and the backup of a monitoring store, whose claim an
    operator makes, so that no object here stands for it. The lint follows
    a file's imports, so a use of the class through a variable that holds
    its module (`core = k8s.core.v1`) is held by review. A plain
    dictionary in its place does not type-check.

**A pod writes to the NAS as the export's anonymous user.** The export
squashes every client, so every NFS write arrives as one user, whatever
the pod runs as, and `restricted` needs nothing of it. A path a pod
writes to is therefore that user's. A path the legacy pods wrote as root
is not, so the head of the wave that lands such an application reads the
owner and re-owns the path on the host.

Worked examples: immich = CNPG (db) + `nas_claim('Immich')`, the one
media root whole (originals, thumbnails and encoded video), with a
read-only `nas_claim` under a class over each of `library` and `upload` in
it + unbacked
claims (`off`) for the server's `/cache` and the ML model cache;
qbittorrent = `nas_claim('')`, the whole
export, since hard links into `Media` need one mount + a claim,
`STANDARD`, for its config/state; syncthing, the one instance, with
dav beside it = `nas_claim('Sync')` + a claim, `STANDARD`, for its index
and device key; the memory service = `nas_claim('Sync/Notes/Claude')`,
the one directory of notes it serves, inside what syncthing carries to
the operator's devices, with no claim beside it, since it keeps nothing
of its own; the library = `nas_claim('Media')`, read-only, one such claim
for each directory it shares, and nothing else, since it writes nothing;
hath = `node_volume_claim('hath-cache')`, the client's state
beside the cache — **preserved but not backed**: the cache is a slice
of the globally distributed H@H archive, not scratch, yet like NAS
volumes its safety net is outside the cluster backup regime: the H@H
network's own replication. Its volume is protected and moved, never
recreated (storage.md §3.3).

**Thumbnails stay with the library.** They are re-derivable, but they
sit under immich's one media root and run to hundreds of gigabytes,
which no worker disk holds. Their latency is NFS's until a measurement
says otherwise (physical/homelab-host.md §5's criterion for revisiting
it).

## 3. Backups: centrally classed, locally declared

Backup *declarations* live with the app (co-location, as everything
else), but their *policies* are central, so rotation is never an ad-hoc
per-app number:

-   **Retention classes in `conventions`** — e.g. `STANDARD` (daily,
    keep 30d), `PRECIOUS` (daily 30d + monthly 12), `BULKY` (weekly,
    keep 4) — each mapping to VolSync/restic `retain` settings plus a
    prune cadence. An app picks a class; nobody writes cron lines or
    retain counts inline. Changing a class is one diff that previews
    across every affected app.
-   **A `claim` under a class** emits, beside the claim, a VolSync
    `ReplicationSource` with the restic mover, scheduled by the retention
    class. It copies a clone of the claim (cluster/storage.md §3.1), and
    writes to the repository at
    `conventions.repo_path` of its namespace and its base name
    (`<bucket>/volsync/<namespace>/<name>`). The repository's password
    is generated into state and protected, since restic opens the
    repository under that password alone; a land retried after a revert
    initializes the path again once its rollback has hidden the first
    land's repository (cluster/storage.md §5). Its Secret is a SealedSecret under the
    claim's base name that carries **the namespace's sealed writer
    key**, one ciphertext sealed namespace-wide so that it opens under
    every repository Secret's name in the namespace, with the
    repository and its password in its template (credentials.md §3).
    Because every backup flows through `claim`, **the program itself is
    the backup inventory** — a report of "everything backed, everything
    exempted (and why)" is derivable from the stacks, no external
    registry to drift.
-   **A read-only `nas_claim` under a class** emits the same beside its
    pair, but for what restores it: the source, over the claim itself and
    not a clone; the password; the repository Secret, with the archive
    bucket's writer key and restic's pack size; and the movers' allow, for
    that bucket's host. In place of VolSync's prune it emits a CronJob that
    cleans the repository once a year, with its rules. The bucket is declared
    once, by `ArchiveBucket`, which is told the repositories it holds
    (cluster/storage.md §4; §5, item 5).
-   **The other backup families plug into the same frame**: CNPG barman
    retention expressed from the same class constants; the monitoring
    stack's `vmbackup` copies of its VictoriaMetrics stores, at
    `conventions.repo_path`, under a writer key of their
    own that `k8s-base`, which declares the monitoring stack, carries
    sealed rather than `apps`; etcd snapshots
    (hourly, ~14d), a platform job of `k8s-base` (storage.md §5), and
    the state-backend pg_dump, a timer on the appliance (ci.md §1), sit
    outside the namespaces' census but follow the same bucket-layout
    and retention vocabulary (storage.md §5 stays the authority on
    targets/RPO). Each family of a namespace is one row of the census
    `conventions.backup.BACKED_NAMESPACES` and one writer key.
-   **Freshness is monitored centrally, not per-app**: one vmalert rule
    family — *any* backup whose last success is older than its class
    threshold alerts. A volume's last success is its source's
    `.status.lastSyncTime`, which kube-state-metrics publishes off the
    source (`kluster.components.monitoring.custom_resources`), and the
    source's creation stands for it where the source has never synced.
    Its class is the label `claim` puts on the source
    (`conventions.RETENTION_LABEL`), since VolSync's own metrics carry
    neither, so a new claim is covered with nothing added.
-   **An empty copy is monitored centrally too**: one family over the
    files each source's mover read at its last sync, restic's count or
    zero where the mover found the claim empty, which the backup-sizes
    reader in `monitoring` reads off each source's status, since VolSync
    publishes no such count
    (`kluster.components.monitoring.backup_sizes`). A claim whose last
    copy has read no file for longer than a day is a finding, one that
    never held a file included, since that is what a backup of the wrong
    place makes (operations.md §12.1). The day passes over the copy
    VolSync takes as soon as a source is made, ahead of what the
    application first writes. It is the period of the daily classes, so
    under a weekly one a single empty copy is a finding. The reader
    reads every source carrying the retention label, under the claim's
    repository, its base name, so a new claim is covered with nothing
    added. **New rule:** a claim that is empty in its ordinary course says
    so, and why, where it is declared, `backed(…, may_be_empty='<reason>')`,
    and no copy of it is judged by what it holds. An application that lost
    its data and wrote a fresh, small state is not seen by this: a copy is
    not compared with the ones before it, and a claim of `local` restores
    itself when it is made (storage.md §3.1). `make-again` reads the same
    declaration beside the repository's `snapshots/` versions in the backup
    bucket and the source's last run: a claim so declared that comes back
    empty is a finding whenever the bucket lists any current or hidden
    snapshot from before the claim was made, or whenever a source run from
    before the claim was made logged anything other than an empty directory,
    and passes otherwise (operations.md §3.8).

## 4. Shaped patterns (the non-trivial apps)

-   **Dedicated-VIP workload (hath)**: its row's one raw port at the
    `Dedicated` front, which `expose` declares as a LoadBalancer Service
    at the dedicated VIP's node's own address, shared with `internet-gw`
    (§1, Exposure) + a `node_volume_claim` of its cache volume
    (storage.md §6) + strict CPU limits + the exporter of its readings,
    a Deployment of its own that mounts the claim's log directory
    read-only (§1, Monitoring). All of them are in the one component
    (architecture.md §3.2), and none of them names a node: the volume's
    entry declares that it follows the dedicated VIP, so the volume's
    node label and the VIP are on the same machine by construction. The
    component declares no egress: the reserved address is on the
    dedicated node's primary private address (architecture.md §3.2), so
    the client leaves by its node's own address, through the node's
    masquerading, as every pod on that node does. The cache volume is
    `protect=True` and moved-never-recreated (storage.md §3.3); its
    claim holds none of the data and is not protected.
-   **Split-horizon app (immich)**: one set of pods and one name, a
    `Route` of its row that sets both `internet` and `lan`
    (`conventions.routes.Route`; immich's row is in
    `conventions.routes.EXPOSURES`). An
    application reached from home and from outside has one name, its
    home side a field of that row, and `Exposure` refuses the same
    service under two. `expose(exposure)` emits an `HTTPRoute` at each
    Gateway the row sets and the public CNAME (§1), and the `dns` stack
    reads the same row for the LAN rewrite. The immich LAN-direct rule
    (never via the cloud path) is thereby structural.
-   **Bulk-egress (qbittorrent + seedwatch)**: held at the home site,
    qbittorrent by its bulk egress and its address on the worker (§1,
    Placement); outbound v6 via the cluster masquerade, inbound v4 via the
    UDM peer-port forward, inbound v6 via a pinhole — both declared
    in the **`physical` stack** with the rest of the UniFi resources
    (the co-location exception, architecture.md §5.1: gateway rules
    follow the gateway's credential tier; this component documents
    the flows and points there); seedwatch in
    the same namespace, talking to the qbittorrent Service and the NAS
    hardlink paths. **seedwatch's page has no sign-in of its own, and
    deletes torrents**, so its row, on `lan` alone, asks for the
    portal's session, which admits the group `bt-users` with two
    factors. Its pod asks no sign-in of what reaches it past the Gateways:
    the node it runs on, a `kubectl port-forward`, and the other pods of
    its namespace.
    **Everybody dials one name, `bt`**, from anywhere:
    split-horizon exposure, a Cloudflare-proxied public name on
    `internet-gw` and the LAN rewrite to `lan-gw`. **A browser gets
    `qui`**, a page of its own image and pod
    (`kluster.components.apps.qbittorrent.qui`), which signs a person in
    through the portal as the client `qbittorrent`, for the group
    `bt-users` with two factors. **A program gets the torrent server's
    API**, at `/api/v2` of the same name, for the server's API key: an
    app on a phone and, from its release 2027.1 on, Home Assistant, as
    seedwatch and `qui` do inside the cluster. So no gate stands on the row, and each server signs its
    callers in itself. The server's own page is at no name, and a
    `kubectl port-forward` opens it, for the server's password
    (operations.md §10.7).
    **`qui` keeps nothing.** It takes its account, its server and its
    rules by its command line and its API alone, so the first container
    of its pod gives it all three at each start, and a new pod ends every
    session there. Its secret at the portal is drawn by the program,
    which hands the portal the digest of it: `qbittorrent` is a client
    the legacy service never had (`conventions.sso.Client.drawn`).
    **seedwatch's policy is `qui`'s too**: its rules are rendered from
    the `Policy` that seedwatch reads
    (`kluster.components.apps.qbittorrent.rules`, which says where the
    two differ), and each only says what it would do while seedwatch
    deletes, which the program states as `rules_dry_run`. Whoever is
    signed in can change a rule on the page until the next start, so an
    hourly CronJob holds what runs to what was rendered, and alerts
    (operations.md §10.7). **The server's log is in the log store**
    ([cluster-infra.md](cluster-infra.md) §1 item 6): the server writes
    it to its container's output, and keeps no file of it. A torrent
    added by its address is logged with that address, which can have the
    tracker's passkey in it, so whoever reads the store reads that too.
-   **Block-volume app (hath's cache)**: a `node_volume_claim`, a static
    volume over the dataset of the node volume the `physical` stack
    attached (a row of `conventions.NODE_VOLUMES`). The client selects
    no node, since the volume's node affinity places it on the node
    volume's node. The row names the directory,
    `/var/mnt/<name>/<directory>`, inside the volume and never the mount
    point, so a volume that failed to mount is a path missing at the
    pod's start (storage.md §6). The H@H network's own replication is
    the dataset's redundancy (storage.md §3.3). No sidecar, no
    privileged namespace for the application, and no filesystem between
    the app and its data. The claim is `ReadWriteOnce`, which a second
    pod on its node mounts, so the exporter beside the client reads the
    client's log file through the same claim, placed on the volume's
    node by the volume.
-   **CNPG-backed app (immich, splitpro, …)**: one call on the
    application base, **`database(resource_name, name, size, retention,
    *, namespace, image, dbname, origin, architecture, resources,
    constraints, writer_key, drill, drill_image, …)`**
    (`kluster.components.apps.database`), which returns the `Database` the
    application reaches it by, the host of its read-write Service, the port
    and the Secret of its owner's credential, and emits the rest
    (storage.md §5):
    -   **One instance, and the call takes no count**: a CNPG `Cluster`
        with `instances: 1` and no standby, on a claim of `size` GiB the
        operator makes of `local`, which holds its WAL too, under its
        application's `constraints` with its architecture and its claim's
        hold composed in, in the claim's
        `blockio` class (through `inheritedMetadata`), and protected. The
        drill's recovered instance states the application's
        `constraints` and the architecture, at the priority the
        application's own constraints give: its claim is made fresh each
        run and holds it nowhere, and for its architecture alone it
        preempts no serving pod. A second instance would cost the
        database's whole memory request again and add a writer to the
        boot volume's cap wherever it lands, so the archive is the
        durability and the drill its proof. It has no disruption budget, which over one instance would
        refuse every eviction and hang each drain of its node.
    -   **The archive**: the Barman Cloud plugin as its WAL archiver,
        to `conventions.repo_path` of the namespace and the
        server name — the database's name by default, or `server_name`
        when set explicitly — in the databases' bucket
        (cluster/storage.md §4), through an
        `ObjectStore` that reads `writer_key`, the namespace's sealed
        writer key of the
        barman family, as the program read it, and holds the plugin's
        sidecar to a CPU limit in every pod it runs in; base backups on the
        retention class's schedule, kept for its reach, since barman
        thins nothing inside its window. A land retried after a revert
        archives to the same path once its rollback has hidden the first
        land's archive (cluster/storage.md §5).
    -   **Its origin, which every call states**, is what the database
        starts from whenever its `Cluster` is made. `OwnArchive` is the
        standing form, from the database's first completed base backup
        on: a recovery of what the archive it writes holds, which
        alone skips barman's check that the path is empty. What is read
        after such a recovery, before the application is let back, is in
        cluster/storage.md §5. A land takes `Empty`, which starts from
        nothing, with the application's SQL, and keeps the check. The
        operator reads the origin only as it makes the database, so a
        change of it leaves a running one as it is (cluster/storage.md
        §5).
    -   **A database names the architecture its data directory is
        written on, for its life. It moves to another only by a logical
        copy into a database landed there.** PostgreSQL restores
        a base backup and its WAL on the same architecture alone: "In any
        case the hardware architecture must be the same"
        ([PostgreSQL 17, "Planning"](https://www.postgresql.org/docs/17/warm-standby.html#STANDBY-PLANNING)).
        On another, a recovery can start and answer, and an index whose
        order follows the processor's misses rows with no error. The
        worker is `amd64` and the control planes are `arm64`, and a claim
        of `local` binds on any of them, so `architecture` holds the
        instance, and every recovery of it, to the nodes that can read
        the data. A database of `amd64` therefore waits for the worker
        while it is away.
    -   **The restore drill**: a CronJob, `<name>-restore-drill`, which
        recovers a throwaway cluster from the newest backup monthly and
        checks that it left recovery and that `drill`, its table's rows
        and its extensions, are there, by a role that changes the
        throwaway cluster and enters its pod and nothing else in the
        namespace. The shape spells the drill's `ScheduledJob`,
        `drill_job`, once, and declares from it the CronJob and, beside
        it, the scheduled-job family's two rules over it
        (operations.md §4, §9.1). The role's `create` names no
        cluster, and a cluster's labels, annotations and
        `inheritedMetadata` reach the pods the operator starts for it,
        so **the drill's cluster is held at admission on its name,
        labels, annotations and `inheritedMetadata`**: one `ValidatingAdmissionPolicy` for every database,
        `drill_admission`, admits a create or update of a `Cluster` by a
        drill's account only under the name its manifest gives and with
        exactly that manifest's labels, annotations and
        `inheritedMetadata`, beside the annotation `kubectl apply`
        writes, read from parameters the shape derives from the
        manifest, a `ConfigMap` labelled `DRILL_ADMISSION_LABEL`. The
        rest of the cluster's `spec` is not held
        ([Aetf/kluster-ops#889](https://github.com/Aetf/kluster-ops/issues/889)).
        It judges no other account, and an expression it cannot
        evaluate refuses the drill, which then fails as any run does.
        The policy and its binding are cluster-scoped, so `k8s-base`
        declares them (§1), with the database operator.
    -   **The pods the shape runs call the API**: the instances carry
        `conventions.API_CLIENT_LABEL` through the `Cluster`'s
        `inheritedMetadata`, and the drill's pod through its template,
        so the namespace declares `API_CLIENTS` (§1). The shape admits
        the operator's namespace to the instances on the instance
        manager's port, which the namespace's default-deny refuses.
    -   **`ImageVolume` extensions (`extensions`)**: optional
        `ExtensionImage` entries (`name`, `image`) emitted under
        `Cluster.spec.postgresql.extensions` and carried into the
        restore drill's manifest, so every instance — the drill's
        recovered instance included — mounts the same extension OCI
        images. Each name follows CNPG's `ExtensionConfiguration` rules:
        lowercase alphanumeric, `_` or `-`, starting and ending with
        alphanumeric, at most 59 characters, and unique once `_` is
        mapped to `-`.
    -   **The owner's memberships (`owner_memberships`)**: the roles the
        application's own role is a member of, such as PostgreSQL's
        `pg_read_all_settings`, emitted under `Cluster.spec.managed`. The
        operator grants them on a running database, and compares them again
        at each start of the instance and each change of the `Cluster`. An
        empty list declares no role, which leaves what was granted. So a database made anew has
        them from any origin. An object inside the database, a function of
        an extension among them, is beyond it, and a superuser grants that
        by hand (operations.md §3.8).
    -   **Declarative `Database` resource (`managed_extensions`)**:
        optional `ManagedExtension` entries (`name`, optional
        `version`) reconciled inside `dbname` by CNPG. When
        non-empty, `database` declares a protected
        `postgresql.cnpg.io/v1` `Database` resource
        (`<name>-<dbname>`) ordered behind the `Cluster`, with
        `ensure: present` and `databaseReclaimPolicy: retain` so
        deleting the custom resource never drops the PostgreSQL
        database. When empty, no `Database` resource is emitted.

    **Major-version policy
    (2026-08-24)** — minors ride the normal renovate image-bump flow;
    majors use CNPG's **declarative offline in-place upgrade**
    (operator ≥1.26 — the cluster-infra.md §1 floor): bumping the
    `imageName` major shuts the cluster down, runs
    `pg_upgrade --check` then `--link`, and restarts. Constraints on
    record: where an operand is self-built (ci.md §4, today `pg_cron`)
    its new-major image must be built and published **before** the
    deploy PR, and where an operand uses an upstream CNPG image with
    `ImageVolume` extension images (today `vchord`) the new-major
    extension image must be published before the deploy PR — extension
    availability for the new major is the real gate; and pg_upgrade
    requires the same distro base across the bump (a Debian-release
    change must never share a PR with a Postgres major). Major pins are **never automerged**: they arrive
    as ordinary human-reviewed deploy PRs, preceded by a verified-fresh
    barman backup — the barman restore is the rollback, and until the
    database's monthly drill has run it is an undrilled one. **A pull
    request that moves a database to a new PostgreSQL major moves its
    archive to a new server name (`server_name` on `database`) with it,
    and an on-demand base backup is taken before anything else is done
    to the database.** `pg_upgrade` gives the data directory a new
    system identifier and resets its timeline to 1, so under the old
    name the upgraded database would write names the archive already
    holds, and a recovery from that archive would follow the old
    histories.
-   **Static-site template (one component, two content sources)**: a
    single `StaticSite` component (`kluster.components.apps.static_site`)
    — stock static server (`nginx-unprivileged`), multi-vhost (one
    instance serves several hostnames, each from a directory under its
    content, the content's root unless the call names another; a name no
    row serves is answered 404). Its routes are `expose`'s, from its rows
    (§1), and the apex's documents add one of their own. It is
    parameterized by where the content comes from:
    -   **Git source** (blog: the apex and `www` of each website zone,
        `conventions.WEB_ZONES`): the blog repo *drives* publishing — its
        workflow's `publish` job commits the `public/` its `build` job
        generated to a **built branch**, `master`, the repo's original
        GitHub-Pages shape, with plain `git`, so no dependency of the
        site runs in the job that holds the token it pushes with. **A
        source commit builds to one tree, byte for byte, on every run**:
        what a build writes comes from the commit, and never from the
        clock, a random draw, an answer from the network or the order in
        which files load. A source of a difference between two builds is
        mended in the site's repository or in the package that brings it.
        So the branch's history grows with the site's content alone, one
        commit per publish that changes the site. It is pushed without
        force, and the blog repo's ruleset on `master` refuses a
        deletion and a non-fast-forward push from any pusher, so the
        revert that is its rollback has a parent to return to. The
        cluster side adds a **git-sync sidecar** pulling that branch into
        an emptyDir, behind a link it swaps to each new checkout in one
        rename. The same sync runs once ahead of the server, in the
        pod's `initContainers`, so a pod serves nothing before the
        branch is there, and the sidecar retries a failed fetch for as
        long as it fails, serving the last checkout meanwhile. Decided
        2026-08-22 over a content-baked image (content is data, not an
        artifact — no image rebuild per post).
        Properties: **zero cross-system credentials** (the cluster
        pulls; blog CI holds nothing of the cluster's), push-to-live in
        ~a sync interval, rollback = git revert on the built branch, no
        PVC (truly stateless → 2 replicas, one per node by a topology
        spread over the nodes, wherever the scheduler places them). A
        private repo would work too (git-sync + a read-only deploy-key
        SealedSecret) — noted, not currently used.
    -   **NAS source** (the "doors" instance: `door-jiahui` on the
        jiahui.love apex, `door-shiyu`, `door` — three vhosts, one
        instance): frozen low-traffic assets whose content must not
        live in a public repo (decided 2026-08-23). They are fixed
        assets, and fixed assets live on the NAS (§2): a read-only
        `nas_claim`, one pod at the home site, ingress still via
        `internet-gw` (cloud → KubeSpan → homelab). Editing = dropping
        files on the existing NAS share — no deploy chain at all, which
        beats both a public repo and an inconvenient image/hostPath
        arrangement.

    **The apex**: a row's `Apex` is one `HTTPRoute` at `internet-gw`'s
    apex listener of each of its zones (`expose`), and the apex's address
    is the `dns` stack's web origin, which the cut retargets to the
    balancer (rfc-008 §4.5). Its `www` is a `Route` of the same
    exposure, a CNAME to the cluster's front.

    The **matrix `.well-known` delegation** rides the blog instance as
    the apex's own documents: `/.well-known/matrix/{server,client}`, the
    two JSON bodies matrix's `delegation` renders from the census's
    `matrix` client, which the program hands the site, so the Matrix
    server's name is stated once, in the census. They are a
    `ConfigMap` the server reads, served at the apex's names alone as
    `application/json`, since the files have no extension to read a type
    from. The CORS header
    (`Access-Control-Allow-Origin: *`) is added by an HTTPRoute
    `ResponseHeaderModifier` on a route of their own at the apex
    listeners, matching their paths exactly, so no other path of the site
    carries it: an exact match outranks the apex route's prefix match.
    The server's configuration gives each document a `location` of its
    own, which sets its type; the header is the route's. That route is
    the component's and not `expose`'s, since no second program reads it
    (rfc-008 §4.1).

    The legacy paths retire with the migration. The blog's paths retired
    with Wave A2: its `rsync` deploy and the blog repository's `deploy:`
    configuration, the deploy key that signed the deploy in to the VPS,
    its purge of Cloudflare's cache, and its directory among the VPS's
    hostPath webroots. The doors' retire with Wave B: their hostPath
    webroots, and kluster-code's nginx component over them, which no name
    reaches once the doors' names are cut.
-   **Single sign-on (an application that signs in through the portal
    over OpenID Connect)**: the application's client is its row of
    `conventions.sso.CLIENTS`, the one census both sides of the client
    read. The row holds what the portal and the application have to
    agree on, and what the portal renders for that one client: the host
    its web redirect addresses are under, in one zone, with their paths;
    who may sign in, as groups each with its factors, first match
    applying; how it proves at the token endpoint that it is the client;
    the scopes it asks for; the proof key for code exchange it sends,
    where the portal requires one; the claims it reads from the ID token,
    each under a scope it asks for; and any redirect address its native
    app answers under a scheme of its own. Where the gateway's proxy
    still serves the application under the retiring LAN zone, its paths
    are registered under that name too, derived from the proxy's census
    (`conventions.gateway.LEGACY_VHOSTS`), so the name leaves the client
    with the proxy's row and the census is not edited for it. A grant
    names a group and never a network, because the address the portal
    sees a browser at is the browser's own word (cluster-infra.md §2). A
    subject in none of a client's groups, a subject with no groups
    included, is refused: the portal renders every policy with
    `default_policy: deny`, because Authelia's own default is
    `two_factor`, and no grant names everyone. `apps` renders Authelia's
    client list from the census, naming each policy and set of claims
    after its client, and gives each application its row. Grafana's row,
    `grafana` under `mon`, is registered with the portal like every
    other, and `k8s-base` hands it to the monitoring component with the
    portal's issuer and the ciphertext of the client's values, beside
    the route rows of the census's exposure keyed by the monitoring
    namespace, where Grafana's Service is. Grafana then signs in through
    the portal, its roles read from the groups
    (`kluster.components.monitoring.grafana`). The client's identifier and secret
    are not in the census. Those of a client the legacy service had are
    sealed in the configuration of the stack that declares its consumer,
    the legacy ciphertext as it is where the consumer keeps its legacy
    namespace and sealed afresh where it does not (§5). A client whose row
    is `drawn` has its name for its identifier and a secret that the
    portal's component draws: the portal reads the secret's digest, and
    the program hands the secret to the application. The census carries every
    client the legacy authentication service carried from Wave A1 on,
    each under the name it keeps across its move, which a route row
    publishes or the `dns` stack points at the legacy VPS (rfc-008 §4.4).
    Authelia's access-control rules for the routes its gate guards are its
    own configuration, in its component, keyed by route rather than by
    client: one rule for each gated row of the census, matching the row's
    names and admitting the subject the component keys by the row's host
    (`kluster.components.apps.authelia.access_rules`). An admission keyed
    by a host that no gated row has is refused, and so is a gated row
    with no admission, on which the portal would deny everyone.
-   **Resource server (an application called with a token of the
    portal's)**: its callers are agent surfaces, the connectors of
    `conventions.sso.CONNECTORS`. A connector signs a person in at the
    portal, is issued a token, and calls the application with it for
    that person. The portal registers each connector from its row as a
    confidential client of its own, whose identifier is its name:
    its policy admits the row's groups and denies everyone else, a
    sign-in carries a proof key for code exchange (S256), and what it is
    issued is an access token, a JWT signed with RS256 for the one
    application its row names, and a refresh token
    (`kluster.components.apps.authelia`, whose `CONNECTOR_ACCESS_TOKEN`
    and `CONNECTOR_REFRESH_TOKEN` say how long each works). The digest
    of its secret, and its redirect address where the census says that
    one is sealed, are of `conventions.sealed.CONNECTOR_SECRETS`. What a
    connector reaches, and how one is cut off, is
    [threat-model.md](../threat-model.md) §2.10. The application is
    no client of the portal's and holds no credential of its own: it
    checks the token against the portal's published keys, that the
    portal issued it, that it has not expired, and that it is for this
    application, its audience.
    **A resource server is one route on `internet`, in the primary zone
    alone, with no gate** (`conventions.sso.resource_row`). A gate would
    answer its callers with a sign-in page, since they present a token
    and hold no portal session, so what admits a call is the server's
    own check. One name in one zone, because a token is for one
    audience, which is the address the server is called at
    (`conventions.sso.audience`): at another name its metadata document
    would name the first, and a caller refuses a document whose
    `resource` is not the address it called (RFC 9728, section 3.3). The
    portal refuses a connector's sign-in that asks for a `resource`
    (RFC 8707) not under that address, and a refresh that names one its
    sign-in did not. A component
    given a row of another shape refuses it, and
    `tests/test_conventions.py` holds the row of each connector's
    application. The server's route names its `paths`: the endpoint, and
    the metadata document its `401` leads to, where a caller reads the
    issuer. The memory service is the one that is built
    (`kluster.components.apps.memhub`): an MCP server over the
    operator's notes for agents on the NAS, whose rollout stops the old
    pod before it starts the new one, since the server replaces a note
    by comparing it first and that holds within one process. How an
    agent is connected to it is [memory.md](../memory.md).
-   **LAN-device backend (`haos` → Home Assistant)**: the entrance to a
    device that is deliberately *not* in the cluster
    (architecture.md §6.8), and the shape of every row that names a
    device. The row's `Exposure` carries the device's address and port
    (`conventions.routes.Device`), and its routes forward to a relay: a
    `socat` pod (`versions:image-device-relay`) on the worker, held at
    the home site by the device it relays to (§1, Placement), whose
    Service is the routes' backend (`expose`'s `backend`). Its namespace
    declares the device's address and port as its reach (§1). Traffic
    flows Envoy at the Gateway → KubeSpan → the relay on the worker →
    the device; the relay forwards at L4, so the `X-Forwarded-For` that
    Envoy sets arrives untouched. The relay's connection leaves
    masqueraded to the worker's own address,
    `conventions.HOMELAB_NODE_IPV4`, which is therefore the peer Home
    Assistant sees on every path through a Gateway. Home Assistant reads
    the client from that header only when the peer is a trusted proxy,
    and answers 400 to any other peer that sends it, so its trusted
    proxies hold the worker's address, and Cloudflare's published ranges
    beside it, since a request through the proxy reaches Envoy from a
    Cloudflare edge, which Envoy appends to the header (rfc-008 §4.1).
    The list is held in Home Assistant's stored HTTP configuration: Home
    Assistant 2026.8 and later ignore an `http:` block in its YAML. The relay is `DeviceRelay`
    (`kluster.components.apps.device`), one for each row that names a
    device, in a namespace named after the row's key in
    `conventions.routes.EXPOSURES`: the front door's readings find a
    route that holds a request open by that key
    (`kluster.lib.monitoring.readings`). The namespace's default-deny
    admits the `ingress` entity, and the relay is the namespace's one
    pod. The relay's own policy lets it out to the device's address and
    port and nowhere else, with no allow to the cluster's DNS, since it
    dials an address. A device that serves TLS on a certificate of its
    own (`self_signed`, as the UPS card does) is dialed over TLS with
    that certificate unverified, a residual of credentials.md §5.2 row 8
    that the component states with the actors that can answer and the
    clause each fails. It is accepted for a device on a network
    threat-model.md §2.9 trusts at the network layer, and the component
    refuses a self-signed device on any other. A device without
    `self_signed` is dialed in the clear. `apps` wires a relay for each
    row that names a device: Home Assistant's, `haos`; the UPS card's,
    `ups`; and thread-dashboard's, `thread`, at the homelab host's leg
    on the cluster VLAN (physical/homelab-host.md §2).
-   **Read-only share with people outside the home (the library)**: whole
    directories of the NAS over WebDAV, which a browser lists too, for the
    portal accounts of one group (`kluster.components.apps.library`). It
    runs the image of the WebDAV server beside syncthing, by the same pin,
    and is a server of its own because that one writes, and serves the
    household's files.
    -   **What it shares is one map**, `ROOTS`: the name a person sees at
        the top, and the path on the NAS. Each row is a read-only
        `nas_claim` mounted whole under the directory the server serves,
        so another row is another claim beside the first and moves
        nothing. A row shares everything under its path, what is put there
        later included, and nothing else of the NAS is in the container.
        An empty path, which `nas_claim` takes for the whole export, is
        refused.
    -   **Nothing is written through it**: the server is given no flag that
        lets a client write, and the volume and its mount are read-only.
    -   **A name that begins with a dot is in no listing**, so a client
        that copies a directory does not take the files still waiting to
        be named. It is no lock: the server answers such a name to whoever
        asks for its path.
    -   **It is reached at the home site's front alone**, behind the
        portal's HTTP Basic, since the file clients it is for cannot
        follow a redirect to a sign-in page. A film is tens
        of gigabytes, so its bytes go by neither the proxy nor a cloud
        node, in either address family. The row has no home side, since the
        people it is for are outside, and the server checks no password
        itself.
    -   **A transfer has no limit here.** The uplink carries every other
        name served from home beside it, so a copy that runs unattended
        carries a limit of its own, in the client (operations.md §10.6,
        which also says how a person is added and removed).

-   **The neighboring project's CI runners**
    (`kluster.components.apps.runners`): a scale set of GitHub's, by
    GitHub's chart, on the worker. Its controller and the definitions are
    `k8s-base`'s (cluster-infra.md §1, item 15).
    -   **Each job gets a pod, which takes the one job and ends.** Two
        run at most, and none stands while no job waits. A pod of the
        controller's namespace, the listener, waits at GitHub for jobs, so
        where none runs, no job is served: each waits in GitHub's queue,
        and nothing fails to say so. The alert `RunnersListenerAway`
        does. Where the listener runs and runners are made, but none gets to
        run its job, `RunnersNotStarting` says so, whatever the cause
        (operations.md §13.10).
    -   **A runner's pod is root in a user namespace of its own**, since a
        job builds and runs containers with `podman` in it. The
        namespace's level is `privileged` for the capabilities that takes,
        and a policy refuses there the rest of what `baseline` refuses. What
        a job is trusted with is
        [threat-model.md](../threat-model.md) §2.11.
    -   **It runs under a seccomp profile of this repository's**, which
        `physical` writes to the worker (physical.md §2) and the pod names.
        The runtime's default refuses `pivot_root` and the key service to
        every container. `podman` uses both, and a sandbox that a job starts
        inside a container, as `bubblewrap` is, makes its root by the first
        alone. The pod starts on no node that lacks the file.
    -   **It runs on the worker and takes no priority**, so that a job
        evicts no application from it. A runner that finds no room waits.
        Its CPU request is a fraction of what a job uses, so that on a full
        worker the applications come first (cluster/nodes.md §4.2).
    -   **What a job writes in bulk is on an ephemeral volume of `local`**,
        40 GiB a runner, which goes with the pod. The volume holds a job to
        that, uncompressed, and a job that writes more fails. With both
        runners at work it is 80 GiB of the worker's pool, which fits there
        beside the claims and what a backup and a restore of them hold
        (`conventions.HOMELAB_POOL_DISK_GIB`; cluster/storage.md §3.4). A
        third runner's would not. `ClaimFilling` says nothing of a
        volume that fills, since it waits 15 minutes and the volume goes
        with its job: the job's own error does.
    -   **The set is registered by a token** (credentials.md §3) at
        that project's repository, under a name that is the label its
        workflows run on. GitHub holds one registration for a name, so two
        clusters cannot serve it side by side.
    -   **A drain of the worker cancels the jobs that run on it**, and a
        person runs them again. There is no disruption budget: one would
        hold a window of operations.md §3.2 until the longest job had
        ended.

## 5. Porting from kluster-code

Most apps port as a rewrite of their kluster-code component onto this
contract — same images, same SealedSecrets (after the sealing-key
restore, cluster-infra.md §1), new exposure/storage declarations. The
migration order and data movement are migration.md's concern; the shape
each app lands in is this document's.

**A ported ciphertext keeps its namespace.** Every legacy SealedSecret an
application keeps is sealed namespace-wide against the legacy sealing
key, which the bring-up carries into the cluster (cluster/migration.md
§1). Its ciphertext is copied as it is into `Pulumi.apps.yaml`'s
`sealedSecrets`, under the legacy Secret's name and then its data keys,
and the component declares it through `sealed_secret`, whose default
scope is namespace-wide for exactly these. A namespace-wide ciphertext
opens only in the namespace it was sealed to, so an application keeps
its legacy namespace's name wherever a ciphertext is ported into it, as
the mail relay does; every other namespace is named after the
application it holds (`conventions.backup.BACKED_NAMESPACES`). Where the
namespace changes, the value is sealed afresh against the cluster's own
key. A value sealed afresh is a register row, and a row of
`conventions.sealed` naming the `credentials` command that seals it; a
ported one is a per-application secret the program enumerates and the
register does not, but for one whose loss loses stored data, which
credentials.md §1 rule 8 makes a register row too.

Two quiet straight-ports, on record so they aren't forgotten: **exim**
(the MTA relay behind immich/splitpro outbound mail — a plain small
app, ClusterIP SMTP; it smarthosts via smtp.gmail.com:587, so port-25
egress reachability constrains nothing; its pod is held to amd64 nodes,
since the exporter of its queue is built for amd64 alone
(`kluster.components.apps.exim.CONSTRAINTS`), and the cloud nodes are
arm64, so the homelab worker is the one node it runs on) and
**stdiscosrv** (syncthing's discovery server — it terminates its own
TLS, so it is a raw port on 8443, and its clients name it with no port,
so a `PortRedirect` on 443 sends them there, which keeps them as they are;
[Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).

exim's DKIM key is the one thing of exim's that "same SealedSecrets"
does not carry. The legacy relay signs with a cert-manager key, pinned
with `rotationPolicy: Never`, which a ported `Certificate` would mint
afresh, leaving every mail zone's `k8s._domainkey` naming a key nobody
signs with. So the port carries the key instead, as the sealed value
`dkim-exim` (`conventions.sealed.DKIM_EXIM`) in the namespace the
legacy relay already uses. `credentials derived dkim-exim record`
writes it from the legacy Secret, refusing a key whose public half is
not `conventions.DKIM_K8S` (credentials.md §4). The component
declares that SealedSecret and mounts it where exim reads `tls.key`,
with no `Certificate`, and keeps selector `k8s`, so the zones' TXT and
`DKIM_K8S` never change. The key is escrowed nowhere: a lost one, or a
retired one, is replaced by a fresh key minted in the cluster under a
new selector, published beside `k8s` in every mail zone before any
mail is signed with it, with `k8s` removed once nothing signs with it.

Authelia's storage encryption key is the second thing "same
SealedSecrets" does not carry. It encrypts the second factors and the
OIDC data in Authelia's database, so a backup of that database opens
with it and nothing else, and the ported `authelia` ciphertext would
leave it with the sealing key as its only root. So it is a register row
instead (credentials.md §1 rule 8): escrowed as `authelia/storage-key`,
and sealed strict from the escrow as the Secret `authelia-storage-key`
(`conventions.sealed.AUTHELIA_STORAGE_KEY`), under the data key
`STORAGE_ENCRYPTION_KEY` the ported Secret carried it under and in
`serving-system`, the namespace the ported server keeps. The ported
`authelia` ciphertext carries the rest of that Secret's data and not
this key, and the server reads the key from the row's Secret.
`credentials derived authelia-storage-key seal` seals the generation the
server is to be given, which is named to it once the escrow holds more
than one; `credentials derived authelia-storage-key generate` draws the first
for an Authelia with no database yet, and a later one only when asked to
rotate (credentials.md §4.2).
