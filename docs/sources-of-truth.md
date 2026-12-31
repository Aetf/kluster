# Sources of Truth

Per domain that a stack of this repository owns or will own: the system
whose writes the live state follows today, what the stack has done to
that state, which legacy tracker takes every change until the cutover
and what "take" means there, the step that flips the domain onto the
stack, and where the tracker, the live state and this repository
disagree. Bring-up reads this before its first `up`.

It sits at the docs root beside [operations.md](operations.md) and
[credentials.md](credentials.md) because it crosses every stack and
every legacy tracker, and it lives exactly as long as the transition
does. Neither operations.md, which is the steady state, nor
[cluster/migration.md](cluster/migration.md), which is sequencing and
data movement for the legacy cluster's workloads, could hold it without
a section that turns false when the transition ends. Each flip's pull
request edits its row, and the pull request of the last flip deletes
this file.

## 1. The rules

1.  **The interim rule.** A change to a domain whose live source of
    truth is a legacy tracker lands in that tracker first and in this
    repository second, in the same sitting, and this repository's
    change is never applied until the domain's row flips. What keeps
    each unapplied stack unapplied in the meantime is §3.
2.  **Column 2 is a dated reading, never a status.** A cell holds the
    reading, its date and the command of §4 that took it. The command
    is the answer: a reading older than the row's last change is taken
    again before anything relies on it.
3.  **A flip's pull request edits its row**, in the change that
    performs or records the flip.
4.  **A flip keeps the live service's feature parity**, unless an
    arrangement recorded in its row says otherwise. Whatever the live
    source of truth provides when the row flips is declared here before
    the flip, or named in the row with the arrangement that retires it.
5.  **A row's retirement is recorded in column 4**: after the arrow,
    each removal commit by repository, or the place and the sweep that
    found nothing there (cluster/migration.md §0 rule 3).

## 2. The table

"Here" is this repository, and "unapplied" is merged and never `up`'d.
B1, C2 and the like are the commands of §4, and every reading below was
taken on 2026-10-04 unless its cell gives another date. N1 to N4 are the notes that follow the table.
Column 5 names issues in the ops repository, where the drift is tracked.

| Row | Domain | (1) Live source of truth today | (2) Stack · apply state | (3) Tracker until the flip · what "take" means | (4) Flip → retirement | (5) Known drift |
|---|---|---|---|---|---|---|
| R1 | `dns` · the Cloudflare zones: base records, mail with DKIM, the `*.zt.ucw.phd` overlay host block, the legacy VPS's anchor in `legacy.py`, the cluster's anchor `kluster.front.unlimited-code.works`, the home site's anchor `home.front.unlimited-code.works` (a direct `CNAME` to `worker.wan.ucw.phd`), `CAA` (`issue ";"`) for hosts maintained by `kluster-ddns` (`homelab.h.ucw.phd` under `*.h.ucw.phd` and `worker.wan.ucw.phd` under `*.wan.ucw.phd`, while `kluster-ddns` on the site gateway (R5) owns both `A` and `AAAA` for `conventions.hosts.ddns_entries()`), direct overlay `A` records for overlay-only declared hosts under `*.h.ucw.phd`, zone CAA, DNSSEC | the `dns` stack, applied as column 3 gives it. Aetf/dns is archived and declares nothing: its pointer commit `fe7cc03` removed `dnsconfig.js` and every workflow, and it holds no secret (note N1) | `dns` · **applied by the deploy chain.** Its first `up` ran on 2026-11-15 from the operator's checkout (physical/gateway-cutover.md §8.2) and reported 57 created, 67 updated and 55 deleted, the deletes being the records note N1 lists, the set B6 printed before it. A second `up`, from `main` once Aetf/kluster#708 declared a TXT over 255 characters and an SRV's priority as Cloudflare reads them back, followed it, and merges apply the stack since physical/gateway-cutover.md §8.3 armed the chain (§3). On 2026-11-15, once physical/gateway-cutover.md §8.4 had published the last DS record, the stack against the zones (`pulumi preview --stack dns --refresh --expect-no-changes`) exited 0 with `139 unchanged`: Cloudflare reads every `ZoneDnssec` back `active` (`kluster-ops#75`). B1 and B3 have not been taken since | none: flipped. A change is a pull request to `components/dns/` or the conventions it reads, and the merge applies it (§3). No application's name points at the legacy VPS: `legacy.py` holds the VPS's own anchor alone, in the primary zone, which goes before the machine is cancelled (cluster/migration.md §4). Of the base records, the parked zones' apex and `www` still address the VPS; the web origin's apex in each website zone and in `jiahui.love` carries the balancer's addresses, the website's `www` is R12's, and `jiahui.love`'s other names alias its apex | flipped by `kluster-ops#75`'s `dns` first `up` (physical/gateway-cutover.md §8.2) → `kluster-ops#7`: Aetf/dns's pointer commit and its archive, and the revocation at Cloudflare of the token its workflow held (note N1). The zones' soak is over, and the way back to DNSControl ended with it: a record the stack gets wrong is corrected forward, by the pull request column 3 gives | none known |
| R2 | `dns` · the AdGuard pair's whole configuration: the rule list each instance answers from, the DNS server's settings, the filter lists, the persistent clients, the filtering, query-log and statistics settings, and each instance's account | the `dns` stack, applied as column 2 gives it. Nothing else writes either instance (note N2), and `gateway-backup-pull` copies the controller's autobackups alone (physical/gateway.md §1.6, Aetf/homelab-ops@ccd8fe8) | `dns` · **applied by the deploy chain**, one `ResolverConfiguration` per instance (declarative/dns.md §3). Its first write is the `up-dns` of deploy run 44966812013, on the merge of Aetf/kluster#454 on 2026-11-22, with U6 taken again just before it as the record of what that write replaced: on both instances 92 user rules, 6 filter lists, 1 client and 0 rewrites. `kluster-ops#223`'s drill followed it, and after its last step `ci-stack dns preview --refresh --diff` reported 153 unchanged with no `[diff: …]` (2026-11-22). B3 has not been taken since | none: flipped. A change is a pull request to `components/dns/` — a rule as a row of a derivation the list is rendered from, a setting in `resolver_settings.py` — and the merge applies it (§3). Every rule the instances answer from is declared — split-horizon exposures, declared hosts (stationary hosts split by asker subnet where they are overlay members and answering every client alike where they are not, `xps` answering wired, Wi-Fi, then overlay on the LAN, `worker` answering its cluster-VLAN IPv4 to every client, and `gw` answering the proxy first and the gateway leg second), host aliases, `wpad` `NXDOMAIN`, overlay members (`*.zt.ucw.phd`), gateway names, and the transitional `home.arpa` rows retiring with `home.arpa`. The Bilibili steering is paused and declared nowhere (`kluster-ops#513`) | flipped by the merge of Aetf/kluster#454, with adguardhome-sync stopped (note N2), and drilled by `kluster-ops#223` → adguardhome-sync's unit, env file and image removed from the homelab host, and the pull's AdGuard transfer removed (Aetf/homelab-ops@ccd8fe8) | `kluster-ops#507`; `kluster-ops#513`; `kluster-ops#514` |
| R3 | `physical` · the cloud fleet in compartment `kluster-physical` (network, nodes, load balancer, addresses, volumes, guardrails) and the Talos day-1 chain | the `physical` stack | `physical` · **applied**, by hand at bring-up and by the deploy chain on every merge since 2026-11-15 (§3). Step 5's first form passed on 2026-11-14: its last `up` reported `212 unchanged` and wrote every output, with the three control planes on Talos v1.13.9 and etcd at three members (`kluster-ops#75`). After the ceremony's last apply, on 2026-11-15, a preview reported `211 unchanged` (`kluster-ops#75`). B1, B2 and the console read of OCI (O1) were not taken | none: flipped. A change is a pull request to the `physical` program or the conventions it reads, and the merge applies it once the `physical` Environment's reviewer approves (§3) | flipped by step 5's first form (physical/gateway-cutover.md §5, `kluster-ops#75`) → none | none known |
| R4 | `physical` · the homelab's libvirt objects: the pool in the dataset `fast/kluster`, and in it the worker's system disk, pool disk and seed, and the domain, the GPU on it | the `physical` stack. The host preparation under them is aconfmgr's, and applied (physical/homelab-host.md, status) | as R3: step 5's first form created the worker, which runs Talos at `192.168.70.10`. Its disks are in the pool `kluster-fast`, at the sizes declared, and it holds its claims on the pool disk (physical/homelab-host.md §1). The domain carries the Arc A380 as a PCI hostdev and starts only while the host has the card on `vfio-pci`, a bind that is aconfmgr's (physical/homelab-host.md §3, §4). Beside them the host holds the domain `haos` and the pool `images` (H3) | none: flipped. The host preparation stays aconfmgr's for good, and a pool defined there would fail an apply (physical/homelab-host.md §4) | flipped by the same run as R3 → none. Growth of either of the worker's disks is the host-side procedure of physical/homelab-host.md §1 | none known |
| R5 | `physical` · the gateway's device state: boot chain, units, `nspawn` settings and machines, `caddy`, authorized keys, device secrets, root filesystems. The ZeroTier machine is new | the `physical` stack, since the cutover window of 2026-11-05: it writes the device's boot chain, units, machines and their settings, and names each machine's root filesystem by the digest the device pulls (physical/gateway.md §1) | `physical` · **applied**: the window's targeted run moved the live container state under the declared paths on 2026-11-05, after which four machines ran with their links and settings files as declared and `check-gateway` reported healthy (`kluster-ops#75`). R3's later runs include the device, and the deploy chain applies it on every merge since 2026-11-15 (§3) | none: flipped. A change is a pull request to `components/gateway/` or `conventions.gateway`, and the merge applies it once the `physical` Environment's reviewer approves (§3) | flipped by the window of physical/gateway-cutover.md (`kluster-ops#75`) → the old trackers' removals: gw-config deleted (yadm `8680198`, note N3) under `kluster-ops#1116`, and what remains of the old paths under `kluster-ops#1123` | none known. The Bilibili steering left the live `Caddyfile` with the window (`kluster-ops#508`), and `kluster-ops#513` decides whether it returns as a declaration |
| R6 | `physical` · the controller census of declarative/physical.md §4: the cluster VLAN's network, its zone, every custom policy on a pair the census orders, whatever traffic it is about, and their order, the one row on Internal → Internal, a pair it shares with the operator's own policies and does not order (physical/gateway.md §4.2 rule 12), the cluster-zone IPv6 allows (`peer-v6` and `front-v6`), the v4 peer-port forward, the home site's front in IPv4, the ssh of each host the internet reaches by it, the site's UPnP settings, the fixed-IP reservations of the homelab host, the UPS card, the XPS workstation's wired and Wi-Fi interfaces, and the PS4's two, static host entries, the site's BGP configuration | the `physical` stack: the window's targeted run applied the cluster VLAN's network, its zone, the address groups and the policies and orders of the census's pairs on 2026-11-05 (`kluster-ops#75`), and the retirement's targeted run applied the site's BGP configuration on 2026-11-14 (physical/gateway-cutover.md §7, `kluster-ops#736`). Both `peer-v6` and `front-v6` target the cluster zone whole, so ISP delegated prefix rotations leave them in force without an apply; the peer-port forward sends the port to the worker, where qbittorrent runs (physical/gateway.md §4.2 rule 6) | `physical` · **applied by the window's targeted run**, 2026-11-05 (`kluster-ops#75`), which read the census's policies ranked ahead of the predefined ones on Internal → External; the site's BGP configuration **applied by the retirement's targeted run**, 2026-11-14 (`kluster-ops#736`), after which the controller held one configuration, switched on. The console read (U5) was not taken | none: a custom policy on a pair the census orders is a census row, and one found in the console is drift (physical/gateway.md §4.2). What the census leaves to the console, the pairs it does not order, but for its one row on Internal → Internal, and the fields of the objects it adopts that it does not own (physical/gateway.md §4.2), stays there for good, recovered from the UniFi autobackup (physical/gateway-cutover.md §7). The server LAN's UPnP opt-in is held in the console until the pinned provider's network update keeps the fields it does not model, and `gateway-health` reads it against the census meanwhile (physical/gateway.md §4.2 rule 8). Intrusion prevention's settings are the console's too, recorded in physical/gateway.md §4.4 | flipped by the window's targeted run; the cluster-zone IPv6 allows by the first apply of the whole stack; the peer-port forward by the apply of qbittorrent's land, which sets `qbittorrentOnWorker` (`kluster-ops#1601`, migration.md §2) → none | none known |
| R7 | `physical` · ZeroTier Central: routes, flow rules, managed DNS, members | the `physical` stack. The run of 2026-12-25 that made this network (`kluster-ops#1571`) created it as declared: its routes, `10.144.0.0/16` and `0.0.0.0/0` via `10.144.1.1`; its flow rules; its managed DNS block; its assignment pools; and RFC 4193 and 6PLANE off. Every roster member is written, the gateway's included. Central holds one setting by hand: the network's MTU, 1280, set through Central's API right after that run and declared as `conventions.overlay.MTU`; the stack's provider has no input for it (physical/gateway.md §2.8, `kluster-ops#834`). Beside the roster, every kluster-code preview and deploy job authorizes a member of its own at Central with a Central token, and deletes it when the job ends | `physical` · **applied**: the deploy of 2026-12-25 created the network and its 13 roster members in one `up`, by the playbook of physical/gateway.md §3. Central, read after it (Z2, and Z3 against Z4), held the network as declared but for the MTU, not yet set, and the roster's members at their addresses. The network's id was synced to CI after the site had moved, and the drift run that followed passed on every stack. An update of 2026-12-26 took one member off with its roster entry and left the MTU at 1280 (`kluster-ops#1571`) | none: flipped. A change is a pull request to `conventions.overlay` (`ROSTER`, `MANAGED_ROUTES`) or `components/overlay/`, and the merge applies it once the `physical` Environment's reviewer approves (§3): the apply deletes a route the census lacks, and admits no member the roster lacks (physical/gateway.md §2.1–2.3). The MTU is changed in `conventions.overlay` and, by the request of physical/gateway.md §2.8, at Central (`kluster-ops#834`) | flipped by the converge of 2026-11-15, on the network before this one → hand edits stop, the MTU aside (`kluster-ops#834`). Two arrangements stand (rule 4): the single-family overlay of physical/gateway.md §2.2, which took every member's two derived IPv6 addresses; and kluster-code's self-authorized CI members, which keep joining outside the roster until the step of `kluster-ops#79` that disables kluster-code's workflows or archives the repository and deletes its `ZEROTIER_CENTRAL_TOKEN` at Central (threat-model.md §2.9) | `kluster-ops#834`: the MTU, declared in `conventions.overlay` and set by hand at Central |
| R8 | `physical` · the B2 buckets `aetf-kluster-backup` and `aetf-kluster-backup-databases`, and their keys | the `physical` stack | as R3: step 5's first form created `aetf-kluster-backup` and its keys on 2026-11-14 and wrote the `backup_*` outputs. `aetf-kluster-backup-databases` and its keys are declared since, and created by the deploy chain on the merge that declares them. The console read of B2 (O2) was not taken | none: flipped | flipped by the same run as R3, after `credentials derived b2-management mint` (credentials.md) → none | none known |
| R9 | `state-backend` · the appliance: compartment `kluster` (network, subnet, reserved address, image, image bucket, instance), the B2 dump bucket and dump key | the `state-backend` stack (physical/state-backend.md, status), since the live drill of rfc-006 §14 slice 6, on 2026-10-09, replaced the box the appliance's earlier script built; what that script had made beside it was deleted by hand (`kluster-ops#462`, steps 0–8). Its box, `state-backend-vm`, is the one the stack launched at 2026-11-18T02:59:09Z, as the checkpoint records it | `state-backend` · **applied locally**, its checkpoint committed (framework/pulumi.md §3.3): the one on `main` holds 18 resources and no pending operation, written 2026-11-17T19:04:47-08:00 by CLI v3.272.0, in `656386910` (B4, read on 2026-11-21). No backend holds it, by design | none: flipped | flipped by that drill → none: rfc-006 §14 slice 7 removed the adoption (Aetf/kluster#537) | none known. `kluster-ops#484`, on the dump key's id, is ruled (a) |
| R10 | `github` · repositories, Environments, gates, protection, labels, variables | the `github` stack. Apps, installations, secret values and account roots are console state by design (framework/github.md §4) | `github` · **applied locally**, as framework/github.md §1 has it. 18 resources (B1). The last `update` succeeded on 2026-10-01; earlier ones ran on 2026-09-25 and 2026-09-18, after a `resource-import` on 2026-09-05, and on 2026-09-25 and 2026-10-01 a failed update came minutes before the one that succeeded (B2). Its plan finds every resource the same (G1) | none: flipped | flipped → none | none known. No schedule runs G1 (framework/github.md §1) |
| R11 | `k8s-base` · everything cluster-scoped in the new cluster | the `k8s-base` stack, for the platform declarative/cluster-infra.md §1 lists. The legacy counterpart is kluster-code's `BaseCluster`, in the legacy cluster, which the legacy kubeconfig's current context reaches (K3) | `k8s-base` · **applied by the deploy chain**: its first `up` is `up-k8s-base` on the merge that committed the copy of the cluster credential into its configuration (`kluster-ops#767`, operations.md §2.5), and merges apply it since (§3). The reading after it (B1, B2) was not taken. Beside the platform it applies Grafana's route on the `mon` row, which is cut, so `k8s-base` writes its public record through a Cloudflare provider of its own on the zones token, and `dns` its rewrite to the `lan` VIP; and Grafana's sign-in through the portal, with the client's values sealed afresh into its configuration | none: flipped. What crosses from the legacy cluster is its sealing key, imported by hand at the first ported manifest (rfc-007 §6.3) | flipped by that first `up` (`kluster-ops#767`) → the legacy base retires with kluster-code (`kluster-ops#79`) | none known |
| R12 | `apps` · each application: namespace, workload, storage, routes, public records | the `apps` stack, for every application of this row and its public records, but an apex's, which is R1's. The legacy counterparts are kluster-code's components, but for qbittorrent's and seedwatch's, which are R13's host units, and the CI runners', a Helm release in `arc-runners`, installed by hand from kluster-code's `docker/gha-runner-values.yaml` and uninstalled ahead of the merge that wires them; each wave's retirement removes its own. The last `update` of kluster-code's `dev` stack, where the merge applies, succeeded on 2026-10-04 from CI, at the head of its `main` (K1, K2), and its deploy workflow is succeeding (G6) | `apps` · **applied by the deploy chain**, with its providers, Wave A1's two applications, Wave A2's, hath, every application of Wave B but Grafana, which is R11's, Wave C's immich, jellyfin and shoko, Wave D's qbittorrent and seedwatch, the memory service, the library, and the neighboring project's CI runners. Wave A1's are the mail relay, and the portal, whose server runs on a copy of the legacy server's claim (rfc-008 §5.2) and whose `auth` row is cut, so `apps` writes its public record and `legacy.py` holds none for it. Wave A2's are the blog; the expense splitter, whose database is recovered from the legacy store at its land; the Matrix server; the NAS's syncthing instance and the WebDAV server beside it; and the discovery server (rfc-008 §5.3). The `split`, `matrix`, `sync`, `dav` and `syncapi` rows and the blog's `www` are cut, so `apps` writes their records, `www` in each website zone, and no record of `dns` holds those names. The blog's apexes publish no record: the web origin among R1's base records gives the apex of each website zone the balancer's addresses. hath serves from the cluster (rfc-008 §5.4): its namespace, its ported login, its cache's claim on the dedicated node's volume, and its client at one replica. Its one row is a raw port at the dedicated node's address, which publishes no record. Wave B's applications are a relay to each of Home Assistant, the UPS card and thread-dashboard; the doors, served from the NAS; and golinks, emailproxy and spoolman, each on a backed-up claim of its own, and emailproxy with its ported configuration (rfc-008 §5.5). The `ups`, `thread` and `go` rows are on `lan` alone, and so is emailproxy's raw port, dialed at `imap` on its own certificate, so `dns` writes their rewrites and nothing publishes a record; `go` is answered at its bare label too: `dns` rewrites the label and `go.h.ucw.phd` beside the name (plus a transitional `go.home.arpa` row), and `apps` attaches the redirect to the name, the `go-bare` route, at the bare-label listener on `lan-gw`, which `k8s-base` declares. The `haos`, `spool` and the doors' `game` and `games` rows are cut, so `apps` writes their records, `game` and `games` in the website co-host's zone, `dns` writes the rewrites of `haos` and `spool` to the `media` VIP, and no record of `dns` holds those names. The doors' apex in `jiahui.love` publishes no record, its address being R1's apex record there, which carries the balancer's addresses. immich is its server, its machine-learning service, a Redis, and a database recovered from the legacy store at its land, on the library in place on the NAS (rfc-008 §5.6). Its `photos` row is cut, so `apps` writes its record, direct, `dns` writes its rewrite to the `lan` VIP, and no record of `dns` holds the name. jellyfin and shoko each run on a backed-up claim of their own and read the library in place on the NAS, and jellyfin keeps its metadata and scrub previews there. jellyfin's `tube` row is cut too: `apps` writes its record, through the proxy, `dns` writes its rewrite to the `media` VIP, and no record of `dns` holds the name. Its discovery is a raw port on the `media` VIP, which publishes no name. The `shoko` row is on `lan` alone, a new name, so `dns` writes its rewrite and nothing publishes a record. qbittorrent and seedwatch share a namespace, each with a backed-up claim of its own, and read the payloads in place on the NAS, which qbittorrent writes (rfc-008 §5.7). No legacy record holds the name `bt`, so qbittorrent's row lands published: `apps` writes its record, through the proxy, and `dns` its rewrite to the `lan` VIP. Its peer port is a raw port at the worker's own address, which publishes no name. The `seedwatch` row is on `lan` alone, so `dns` writes its rewrite and nothing publishes a record. The memory service is of no wave, since the legacy cluster runs none: its row, `memory`, is on `internet` alone and no legacy record holds the name, so `apps` writes its record. Nor does the legacy cluster run the library, which reads the NAS in place: its row, `library`, is on `internet` alone, at the home site's front, and `apps` writes its record, direct, to the front's name, which is R1's. The CI runners are of no wave either: a scale set of GitHub's in a namespace of its own, with its registration sealed into the configuration, and with no route, record or claim (declarative/workloads.md §4). The stack's first `up` is `up-apps` on the merge that committed the copy of the cluster credential into its configuration (`kluster-ops#767`, operations.md §2.5), and merges apply it since (§3). The reading after it (B1, B2) was not taken | none: flipped. A change is a pull request to the application's component or its row of `conventions/routes.py`, and the merge applies it (§3) | per application, its wave's land and cut (migration.md §0 rule 1, §2): the land wires its component with its public rows held, and the cut deletes its `legacy.py` block and releases the rows (declarative/dns.md §6, note N4) → its kluster-code component removed at the end of its wave's soak, a piece of the wave's retirement, which is recorded before the next head starts (migration.md §0 rule 3; §1 rule 5); kluster-code itself retires under `kluster-ops#79`. The CI runners flip by the merge that wires them, once the legacy release is gone from GitHub, which holds one registration for their name → the legacy namespace `arc-runners` with its Secret, the classic token in it, the legacy controller's release and definitions, and kluster-code's build of the image with its values file (`kluster-ops#1679`). **Wave A1's portal, the legacy authelia, retired on 2026-12-05** (`kluster-ops#1129`): kluster-code removed it in Aetf/kluster-code@b97201c, and what its deploy left, the Redis claim, the server's and the Redis's `Retain` volumes and their directories on the homelab host, was removed by hand; here, `b5a05b1d0` reworded a comment that named it, and what still places its Secret, its claim or its server in the legacy cluster, the storage key's import and credentials.md §2.2 among it, goes under `kluster-ops#1134`; S1, with `authelia` for the pattern, found nothing in homelab-ops, homelab-containers or yadm, S2 nothing on the homelab host, and a `grep` of the gateway's Caddy configuration nothing on the gateway. The wave's other application, the mail relay, has nothing to retire yet: the legacy relay keeps relaying for its legacy senders until Wave C's head (migration.md §0 rule 1). **Wave A2 retired on 2026-12-11** (`kluster-ops#1136`): kluster-code removed both syncthing instances, the discovery server, the WebDAV server, the expense splitter with the build of its database's image, the Matrix server and the blog's site in Aetf/kluster-code@d16d79a. Before it merged, the claims of the cloud replica and of the WebDAV server in the legacy JuiceFS filesystem were emptied, and what its deploy left, five `Retain` volumes and the directories of the three on the homelab host, was removed by hand. The blog repository dropped its `rsync` deploy in Aetf/Aetf.github.io@9837624, and the deploy's two secrets and the repository's `github-pages` environment are deleted. Its Pages site stays registered, since GitHub does not let a user's `<user>.github.io` repository deactivate it, and serves nothing: `https://aetf.github.io/` answers `404`. The operator revoked the deploy's token at Cloudflare. On the VPS, the deploy key's line in `aetf`'s `authorized_keys`, `webroot/blog` and `webroot/webdav` are deleted, and the operator removed the `syncthing` service from the `internet` zone of its firewall. yadm `04fd7a9` drops `sync-nas-pv` from the comment of the homelab host's k3s drop-in. With the wave's names and the blog deploy's verbs for the pattern, S1 found nothing of the wave left in kluster-code, homelab-ops, homelab-containers or the rest of yadm, S2 nothing on the homelab host, and a `grep` of the gateway's Caddy configuration, units, network files and boot scripts nothing on the gateway. Here, Aetf/kluster#1178 rewrote the prose that named the wave's legacy paths and dropped `deployer` from the word list. What stays: the legacy bucket of the expense splitter's database and its credential, until Wave F (migration.md §4 item 3); the VPS and its SSH port, until it is cancelled, and its `archvps.hosts` record, which goes first (migration.md §4 item 1); and kluster-code's nginx, its volume over the VPS's `webroot` directory and the doors' directories in it, until Wave B | none known |
| R13 | `apps` · the host services that move into the cluster: qbittorrent-nox and seedwatch (Wave D) | the `apps` stack, which declares both (R12). Their units on the homelab host, `qbittorrent-nox@aetf` and the `seedwatch` user unit, are stopped (H2), and aconfmgr and yadm hold them so until the retirement, as the way back (migration.md §2) | `apps` · declares both | none: flipped. A change is R12's | the wave's land (`kluster-ops#1601`) and cut (migration.md §2) → Wave D's retirement (migration.md §0 rule 3; §1 rule 5): the removal commits in yadm and aconfmgr | none known |

**No stack owns, now or later:** the homelab host itself under yadm and
aconfmgr, with the HAOS domain, dmarc-check and the NAS role
(migration.md §2, "not migrating"; declarative/physical.md §3); the
legacy cluster's state backend, the `kluster-state-backend` user unit,
which is running (H2) and whose Postgres stops last, in Wave F
(migration.md §4); and the controller's and the forge's console state
outside their censuses, the controller's holding whole every pair it
orders, so nothing custom on such a pair is console state.

**N1. R1's flip.** The `dns` first `up` (`kluster-ops#75`), run from
the operator's checkout on 2026-11-15 as physical/gateway-cutover.md
§8.2 gives it, is the zones' cutover: from it on, the `dns` stack is
what writes every zone. Aetf/dns is retired. Its pointer commit,
`fe7cc03`, removed `dnsconfig.js`, `creds.json`, `spfcache.json` and
every workflow and left a README pointing here; its
`CLOUDFLARE_API_TOKEN` secret is deleted, the token that secret held
is revoked at Cloudflare (`kluster-ops#7`), and the repository stays
archived as the zones' history before the cutover.

**The first `up` deleted the `DnsRecord`s in the `dns` state that the
program does not declare.** The import took the live records, so the
state held what DNSControl published, and what of that the declaration
leaves out the first `up` deleted at Cloudflare, but for the last class
below, which Cloudflare no longer held. Each falls in one of these
classes, and each class has its ruling. The members are the live records
of 2026-10-04, which matched Aetf/dns at `e865032`, less the
declaration, listed by zone and label:

-   **Every record of a parked zone but its apex and `www`**, the copies
    DNSControl published there: rfc-003 §5.3 and §5.4. In each of
    `peifeng.phd` and `ucw.phd`:
    -   the legacy anchor `archvps.hosts`;
    -   the `*.zt` names of DNSControl's block, which are not the
        roster's: `Aetf-Arch-XPS.zt`, `OnePlus6T.zt`, `Aetf-Laptop.zt`,
        `Aetf-Arch-VPS.zt`, `Aetf-Arch-Homelab.zt` and `haos.zt`;
    -   the application labels `auth`, `k8s`, `mon`, `photos`, `bt`,
        `files`, `dav`, `mcmap`, `login`, `sync`, `syncapi`, `matrix`,
        `test`, `haos`, `tube` and `spool`, and the SRV
        `_matrix-identity._tcp`.
-   **A primary-zone name no application owns**: rfc-003 §4.5. In
    `unlimited-code.works`: `login`, `k8s`, `test`, `files`, `mcmap` and
    `archvps.stats`.
-   **A primary-zone `*.zt` name whose device has no
    `conventions.overlay.ROSTER` entry**: the overlay block publishes one
    name per roster member and nothing else (`kluster-ops#510`, ruled on
    2026-10-08). In `unlimited-code.works`: `Aetf-Laptop.zt`.
-   **A record Aetf/dns removed after `e865032`**, which its own push
    had already deleted from Cloudflare. In `jiahui.id`: the apex `A`
    and the `www` `A`, which addressed a Google Site that no longer
    exists (Aetf/dns `47ab103`, `kluster-ops#702`). No `up` deletes one:
    the pinned provider's delete reports Cloudflare's not-found answer
    as a failure, and only its read drops a record Cloudflare no longer
    holds from state. The refresh of the two that physical/gateway-cutover.md
    §8.2 runs before B6 takes them out of state, so neither B6 nor the
    `up` prints them.

**The website co-host, `unlimitedcodeworks.xyz`, has none**
(`kluster-ops#202`): the overlay block and the legacy anchor rfc-003
§5.3 keeps out of it were never live there, so its state held neither.

B6, taken before the `up` and after that refresh, printed every record
above but the ones already gone live, and the `up`'s deletes were the
same set. From then on, a line it prints is a record in state that the
program no longer declares, which the next `up` deletes.

**N2. Nothing but the `dns` stack writes either resolver.** The
synchronizer that copied alice's configuration to bob is removed from
the homelab host, with its unit, env file and image (`kluster-ops#223`),
and `bili-cdn-probe` writes neither resolver
(Aetf/homelab-ops@d8d0166).

**N3. gw-config is deleted** (yadm `8680198`), so no other tracker
writes the device. Its `deploy.sh` stays in yadm's history and is
never run from there: its `rsync` calls carry `--delete` into
`/data/on_boot.d/`, `/data/custom/units/` and both `nspawn`
directories, which would overwrite the declared files. The daily check
of the device is `check-gateway`, which holds it to the declared
layout and has run since the last check of physical/gateway-cutover.md
§5.

**N4. An application flips in two merges, its land and its cut**
(declarative/dns.md §6, migration.md §0 rule 1). The land wires its
component with its rows on `internet` held by the legacy VPS, so the
application runs and is verified at the cluster's front door while its
name still resolves to the legacy side; the cut deletes its `legacy.py` block and
takes the wrapper off its rows. `deploy.yml` runs `up-k8s-base` and
`up-apps` behind `up-dns` (framework/ci.md §3), so one run deletes the old
record and creates the new one. `legacy.py` holds only the legacy VPS
anchor (`archvps.hosts`, Wave F) and no application names.

## 3. What keeps an unapplied stack unapplied

Merging to `main` is an apply for the stacks the CI chain deploys
(framework/ci.md §3), and every merge runs that chain: `deploy.yml` is
enabled, by physical/gateway-cutover.md §8.3, and
`gh api repos/Aetf/kluster/actions/workflows/deploy.yml --jq .state`
answers `active`. So the interim rule's "never applied" rests, stack by
stack, on something other than the merge:

-   **`dns`:** nothing, since it has flipped (R1): every merge that has
    something for it to write applies it. Nothing stops the chain there:
    physical/gateway-cutover.md §8.3's sync has put a ZeroTier identity in each of the `dns`,
    `physical` and `physical-plan` Environments (G3), without which the
    chain stops at `plan-physical`, and the `dns` Environment has no
    protection rule (G2). No reviewer is added (operator ruling,
    `kluster-ops#505`).
-   **`physical`:** nothing, since it has flipped (R3–R8): a merge that
    changes a resource of it applies it once the `physical` Environment's
    reviewer approves (G2; framework/ci.md §3).
-   **`k8s-base` and `apps`:** nothing at the stack: each holds a copy
    of the cluster credential in its configuration (operations.md §2.5),
    so a merge applies either where it has something to write, and their
    Environments take no reviewer (`kluster-ops#615`). `k8s-base` has
    flipped (R11). The rows of `apps` flip by merge (R12), so what keeps an application that has
    not migrated unapplied is that its component is not wired: it merges
    with no program calling it, which declares nothing and changes
    nothing live (cluster/migration.md §0 rule 1). The applications R12
    names are wired, and the merge that wires them applies them: their
    namespaces, workloads, Secrets, claims, databases and routes. A row
    that is cut publishes its record from `apps` too, and a held one
    publishes none (R12).
-   **`state-backend` and `github`:** operator stacks, which no job runs
    (framework/pulumi.md §3.3).

## 4. Taking the readings again

The script reads only. Nothing below runs `pulumi up`, `pulumi refresh`
or `pulumi import`, or sends an HTTP request other than a GET, and each
group says how its commands are known to read only. It is pasted from
the primary checkout, which holds `.credentials/`.

The readings of 2026-10-04 departed from it in two places:

-   **Z1 was skipped.** It needs root, and Z3 reads what it would.
-   **None went through `ci-stack`.** B2 and B3 ran `pulumi` through
    `pq`, and U6 and Z ran it bare, under the stack passphrase. For Z
    that passphrase no longer decrypts `Pulumi.physical.yaml`: the
    readings predate `physical`'s passphrase of its own, which took over
    its configuration on 2026-10-08 (`kluster-ops#487`,
    Aetf/kluster#446).

The console reads (O1, O2, U5) were not taken.

```sh
setopt interactivecomments 2>/dev/null
cd ~/kluster
B="$(cat .credentials/state-backend/backend-url)"; : "${B:?the backend-url slot is empty}"
pq() { mise x -- env PULUMI_BACKEND_URL="$B" PULUMI_CONFIG_PASSPHRASE=not-the-passphrase PULUMI_SKIP_UPDATE_CHECK=1 pulumi "$@"; }
```

`env` runs inside `mise x` because `mise.toml`'s `[env]` sets
`PULUMI_CONFIG_PASSPHRASE` from the slot, over any outer value, and the
`libpq` variables come from that same `[env]`. The dummy is the
falsifier for "nothing is decrypted": a decryption fails with
`incorrect passphrase` instead of succeeding. `pq` is for what names no
stack CI deploys: the backend's own listing, and the history of
`github`. A read of a stack CI deploys goes through `ci-stack`
(framework/pulumi.md §3.4), which gives it that stack's real
passphrase, so what holds B2, B3 and B6 to decrypting nothing there is
the source of the pinned CLI, as each says below. That says nothing of a
later release, so a checksum of the stack files is taken around the
group, as U6 takes one: a path that decrypts can rewrite a stack file,
and `stack files unchanged` says none did. Ahead of `pulumi`, `ci-stack`
reads the forge's `main` with `git ls-remote`, which writes no ref, and
has `jj` snapshot the working copy, as every `jj` command does.

#### B — the state backend

```sh
# B1 every stack in the backend, its resource count, its last write
pq stack ls --all --json | mise x -- jq -r '.[] | [.name, "resources=\(.resourceCount // 0)", "written=\(.lastUpdate // "-")", (if .updateInProgress then "UPDATE IN PROGRESS" else "" end)] | @tsv'

# the stack files, which B2 to B6 leave as they are
h="$(sha256sum Pulumi.*.yaml)"

# B2 the whole history of each stack, classified
history_of() {
  if [ "$1" = github ]; then pq stack history --stack github --json --page-size 1000
  else mise x uv -- uv run ci-stack "$1" stack history --json --page-size 1000; fi
}
for s in dns github physical k8s-base apps; do
  history_of "$s" | mise x -- jq -r --arg s "$s" '
    def actor: .environment as $e
      | (if ($e["ci.system"] // "") == "" then "local"
         else "ci " + ($e["ci.build.url"] // $e["ci.system"]) end)
      + (if $e["exec.agent"] then " agent=" + $e["exec.agent"] else "" end)
      + " @" + (($e["git.head"] // "?")[0:12])
      + (if $e["git.dirty"] == "true" then "+dirty" else "" end)
      + (if $e["vcs.root"] then " root=" + $e["vcs.root"] else "" end);
    def changes: (.resourceChanges // {}) | to_entries | map("\(.key)=\(.value)") | join(",");
    (. // []) as $h
    | ($h | map(select(.kind == "update" or .kind == "destroy"))) as $w
    | "\($s): " + (if ($h | length) == 0 then "no history"
        elif ($w | length) == 0 then "never applied (" + ($h | map(.kind) | unique | join(",")) + ")"
        else "applied or attempted: last \($w[0].kind) \($w[0].result) \($w[0].startTime) by \($w[0] | actor)" end),
      ($h[] | "    \(.startTime)  \(.kind)  \(.result)  \(actor)  \(changes)")'
done

# B3 the dns resources by type
mise x uv -- uv run ci-stack dns stack export | mise x -- jq -r '.deployment.resources[].type' | sort | uniq -c | sort -rn

# B4 the committed state-backend checkpoint, which no backend holds
F=checkpoints/.pulumi/stacks/kluster-py/state-backend.json
git show main:"$F" | mise x -- jq -r '.checkpoint.latest | "resources=\(.resources // [] | length) pending=\(.pending_operations // [] | length) written=\(.manifest.time) cli=\(.manifest.version)"'
git log main --format='%h %ad %an  %s' --date=short -- "$F"
cmp -s <(git show main:"$F") "$F" && echo "the working copy holds main's checkpoint" || echo "the working copy holds a run main lacks"

# B5 whose box serves the state
A="$(mise x uv -- uv run python -c 'from kluster.lib.state_backend import settings as s; print(f"{s.ADDRESS}:{s.PORT}")')"
openssl s_client -starttls postgres -connect "$A" </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
mise x uv -- uv run python -c 'import yaml; print(yaml.safe_load(open("Pulumi.state-backend.yaml"))["config"]["kluster-py:serverCertificate"])' | openssl x509 -noout -fingerprint -sha256

# B6 the dns records in state that the program does not declare: the next up's deletes (note N1)
mise x uv -- uv run ci-stack dns stack export | mise x uv -- uv run python -c 'import json, sys; from kluster.conventions import ALL_ZONES; from kluster.components.dns import LEGACY, base, zone_records; b = (*base.blocks(anchors=base.AnchorAddresses("", "")), *LEGACY); d = {f"{z}-{r.resource_key}" for z in ALL_ZONES for r in zone_records(z, b)}; s = [(r["urn"].rsplit("::", 1)[1], r.get("inputs", {})) for r in json.load(sys.stdin)["deployment"]["resources"] if r["type"] == "cloudflare:index/dnsRecord:DnsRecord"]; print(*sorted("\t".join((n, i.get("name", "?"), i.get("type", "?"))) for n, i in s if n not in d), sep="\n")'
[ "$h" = "$(sha256sum Pulumi.*.yaml)" ] && echo "stack files unchanged"
```

-   **B1** lists checkpoints and cannot write. `resourceCount` counts
    every resource in the checkpoint, the root stack and the providers
    included. `lastUpdate` is the checkpoint's `manifest.time`, which
    any write moves, an import included, so it is not an apply date
    (`pkg/backend/diy/stack.go` at the pinned CLI). `state-backend` is
    absent by design (B4).
-   **B2** loads each stack load-only, and sets up decryption only under
    `--show-secrets` (`pkg/cmd/pulumi/stack/stack_history.go` at the
    pinned CLI). That
    flag is omitted, because its path can also rewrite the stack file.
    The page size is set because the default is ten and the backend
    pages newest first.
    -   Reading the kinds: `update` and `destroy` write the live system,
        and a `failed` one may have written part of it. `resource-import`
        and `refresh` write state alone.
    -   A `pulumi stack import` records nothing in this backend:
        `ImportDeployment` in `pkg/backend/diy/backend.go` saves the
        checkpoint and no history. So resources in B1 with no history in
        B2 mean a checkpoint carried in that way, with nothing from
        before it readable here.
    -   The backend records no user or host. `local` is any run that is
        not CI, a workstation's or an agent session's, and `agent=` names
        the agent where the entry carries `exec.agent`. The CLI sets that
        key from its own environment unless the hidden `--exec-agent` flag
        names one (`addExecutionMetadataToEnvironment` in
        `pkg/cmd/pulumi/metadata/metadata.go`, `Detect` in
        `sdk/go/common/util/agentdetect/agentdetect.go`, at the pinned
        CLI): `AI_AGENT`, trimmed and lowercased, which is how a Claude
        Code session records `claude-code_<version>_agent`, and otherwise
        the name of the first agent whose marker variable is set, `claude`
        for `CLAUDECODE`.
        That detection arrived in Pulumi 3.230.0 (its changelog,
        `pulumi/pulumi#22497`); an earlier CLI records the key from the
        flag alone. Every version `mise.toml` has pinned, from 3.257.0 on,
        is past it and reads both variables. Nothing this repository runs
        passes the flag: its workflows and scripts call the CLI itself. So
        `agent=` is the CLI's own detection from the run's environment,
        and its absence means only that none was recorded: an agent whose
        variables did not reach the CLI's environment leaves no key, and
        neither does a run by an earlier, unpinned CLI.
    -   `git.head` is the commit at `HEAD` of the repository Pulumi finds
        by walking up from the program's directory to the first entry
        named `.git`, and `git.dirty` is whether `git status` run in that
        directory prints anything
        (`GetGitRepository` in `sdk/go/common/util/gitutil/git.go`,
        `addGitCommitMetadata` in `pkg/cmd/pulumi/metadata/metadata.go`).
        Which commit that is depends on where the run started. `jj`
        keeps each git `HEAD` at the `@-` of the working copy it belongs
        to, as of the last `jj` command that updated that working copy,
        which a snapshot alone does not (framework/dispatch.md §1.2):
        -   From the primary checkout, `git.head` is the primary's `@-`.
        -   From a workspace that is a git worktree, which is what
            `jj workspace add` run in the primary makes, the walk stops
            at the workspace's own `.git` file, and `git.head` is that
            workspace's `@-`, not the primary's commit. Work still in the
            workspace's `@` is named by no key; it shows as `+dirty`.
        -   From a workspace that is no worktree, the walk reaches the
            primary's `.git`: `git.head` is the primary's `@-`, and the
            `git status` behind `+dirty` answers about the primary's
            tree, whose `.gitignore` covers the workspace. Its own work,
            committed or not, is named by no key and does not show as
            `+dirty`.

        `git.headName` is absent in each case, since that `HEAD` is
        detached. `vcs.root`, which B2 prints as `root=`, tells the last
        case apart: it is the program's path from the root git found, `.`
        from the primary or a worktree and `.claude/workspaces/<name>` from
        a workspace that is no worktree. These keys, `exec.agent`
        included, are in the history entry alone: the stored deployment
        (B3) carries none of them.
-   **B3:** `stack export` prints the stored deployment. It
    deserializes, which is where decryption happens, only under
    `--show-secrets` (`stack_export.go` at the pinned CLI).
-   **B4:** `git show` and `git log` read objects, and `cmp` reads
    files. The stack's `history/` never leaves the machine that ran it
    (framework/pulumi.md §3.3), so the landed commits are its record.
-   **B5** is a TLS handshake and a local parse. Equal fingerprints mean
    the stack's box serves; different ones mean a box serves under a
    certificate the stack's configuration does not hold, as the box the
    appliance's earlier script built did.
-   **B6** is B3's export, which decrypts nothing, piped into a local
    parse. The declared set is the program's own derivation: the blocks
    `stacks/dns.py` declares, `base.blocks` and `LEGACY`, through
    `zone_records`, each record named as `ManagedZone` names it,
    `<zone>-<key>`. The cluster front's addresses are left empty, because a
    record's name does not depend on its content. What it prints is one
    line per record in state outside that set: the state name, then the
    name and type the state's inputs hold, or `?` where they hold none.
    It errs loudly rather than quietly: were `ManagedZone`'s naming to
    move without B6, every record in state would print. It was not among
    the readings of 2026-10-04; it was taken before the `dns` first up
    (note N1).

#### C — CAA and DS, as DNS serves them

```sh
# C2 CAA at each authoritative server, DS at each parent
for z in $(mise x uv -- uv run python -c 'from kluster import conventions as c; print(*c.ALL_ZONES)'); do
  ns="$(drill NS "$z" | awk '/^;/ {next} $4 == "NS" {print $5; exit}')"
  printf '%s\tCAA: %s\tDS: %s\n' "$z" \
    "$(drill CAA "$z" @"$ns" | awk '/^;/ {next} $4 == "CAA" {$1 = $2 = $3 = $4 = ""; printf "%s;", $0}')" \
    "$(drill DS "$z" | awk '/^;/ {next} $4 == "DS" {printf "%s/%s;", $5, $6}')"
done
```

-   **C2** is DNS queries, through `drill`.

#### X — the DKIM key, in all three places

```sh
mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/config" config current-context
mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/config" get secret -A --field-selector metadata.name=cert-dkim-exim -o jsonpath='{.items[0].data.tls\.key}' | base64 -d | openssl pkey -pubout -outform DER | sha256sum
for z in $(mise x uv -- uv run python -c 'from kluster.components.dns.base import MAIL_ZONES; print(*MAIL_ZONES)'); do
  ns="$(drill NS "$z" | awk '/^;/ {next} $4 == "NS" {print $5; exit}')"
  drill TXT "k8s._domainkey.$z" @"$ns" | awk '/^;/ {next} $4 == "TXT" {$1 = $2 = $3 = $4 = ""; print}' | tr -d '" \n' | sed 's/.*p=//' | base64 -d | sha256sum
done
mise x uv -- uv run python -c 'from kluster.conventions import DKIM_K8S as k; print(k.split("p=", 1)[1])' | base64 -d | sha256sum
```

One digest for the key the legacy relay signs with, one for the TXT in
each mail zone, and one for `DKIM_K8S`; on 2026-10-04 they were one
digest, so the DKIM key is in no row's drift. `kubectl get` is a read
verb, `drill` a query, and the last line a constant.

In the new cluster the key is the Secret `dkim-exim`
(`conventions.sealed.DKIM_EXIM`), which `credentials derived dkim-exim
record` seals from the legacy one after refusing any other key. At
exim's wave (cluster/migration.md §2), read from the new cluster, its
line gives the same digest as the legacy Secret's:

```sh
mise x -- kubectl get secret -A --field-selector metadata.name=dkim-exim -o jsonpath='{.items[0].data.tls\.key}' | base64 -d | openssl pkey -pubout -outform DER | sha256sum
```

#### U — the gateway

```sh
# U6 the resolvers' whole configuration, into a private directory
h="$(sha256sum Pulumi.dns.yaml)"; AU="$(mise x uv -- uv run ci-stack dns config get adguardUsername)"; AP="$(mise x uv -- uv run ci-stack dns config get adguardPassword)"; [ "$h" = "$(sha256sum Pulumi.dns.yaml)" ] && echo "stack file unchanged"
ag() { printf 'user = "%s:%s"\n' "$AU" "$AP" | curl -fsS -K - "http://$1/control/$2"; }
R=~/.cache/adguard-u6/"$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$R" && chmod 700 "$R"
for r in $(mise x uv -- uv run python -c 'from kluster import conventions as c; print(*(f"{r.name}={r.address}" for r in c.gateway.RESOLVERS))'); do
  n=${r%%=*}; a=${r#*=}
  ag "$a" status >/dev/null || { echo "$n refused the login: stopping"; break; }
  for e in status dns_info access/list filtering/status safebrowsing/status parental/status safesearch/status blocked_services/get clients querylog/config stats/config rewrite/list rewrite/settings tls/status dhcp/status; do
    ag "$a" "$e" > "$R/$n-${e//\//_}.json" || echo "$n $e failed"
  done
  ssh gw "cat /data/custom/machines/$n/state/AdGuardHome.yaml" > "$R/$n-AdGuardHome.yaml"
done
```

-   **U6** is a GET to every endpoint the `dns` stack's resources read,
    and to the rewrite list, TLS and DHCP besides, then a `cat` of each
    instance's file in the machine's state directory. The login is read
    out of the stack's configuration, which decrypts with the real stack
    passphrase that `ci-stack` supplies here; nothing else in the script
    is decrypted with it. Each `config get` reads one secret and rewrites the stack file
    only when the secrets manager's state changes
    (`pkg/cmd/pulumi/config/config.go`, `getConfig`), which the
    surrounding checksum would show. The login goes
    to `curl` on standard input rather than on its command line, and is
    tried once per instance before anything else: an instance blocks an
    address for fifteen minutes after five refused logins, a correct one
    included. The directory holds what is private — the accounts'
    hashes, the console's MAC addresses — so a reading posted to an
    issue is a sanitized copy of it.
-   **U5** is the controller, read in its console: the bridged provider
    is this repository's only client of the controller's API, and a
    `physical` preview refuses without the B2 keys. It reads whether
    Networks lists a cluster VLAN object, whether the zone list has a
    cluster zone, and, in Port Forwarding and the UPnP leases, what holds
    the peer port.

#### K — the legacy cluster through kluster-code

```sh
# K1
(cd ~/kluster-code && mise x -- env PULUMI_CONFIG_PASSPHRASE=not-the-passphrase pulumi stack history --stack dev --json --page-size 5) | mise x -- jq -r '.[] | "\(.startTime)  \(.kind)  \(.result)  \(.environment["ci.build.url"] // "local")  @\((.environment["git.head"] // "?")[0:12])"'
# K2
mise x -- gh api repos/Aetf/kluster-code/commits/main --jq '.sha[0:12]'
# K3
mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/config" get nodes -o wide
```

-   **K1** reads the legacy backend that kluster-code's `mise.toml`
    names, under the dummy passphrase, as `pq` reads this one. In kluster-code the merge is
    the apply, so its last `update` at K2's head means `main` is
    applied.
-   **K3** shows which cluster the current context of the legacy
    kubeconfig reaches.

#### G — GitHub

```sh
# G1
mise x uv -- uv run operator-stack github plan; echo "exit=$?"
# G2
mise x -- gh api repos/Aetf/kluster/environments --jq '.environments[] | "\(.name)\t\([.protection_rules[]?.type] | join(","))"'
# G3
for e in dns physical physical-plan; do printf '%s: ' "$e"; mise x -- gh api "repos/Aetf/kluster/environments/$e/secrets" --jq '[.secrets[].name] | join(" ")'; done
# G4
R="$(mise x -- gh run list --repo Aetf/kluster --workflow deploy.yml --limit 1 --json databaseId --jq '.[0].databaseId')"; mise x -- gh run view "$R" --repo Aetf/kluster --json jobs --jq '.jobs[] | "\(.name)\t\(.conclusion)"'
# G6
mise x -- gh run list --repo Aetf/kluster-code --workflow pulumi-deploy.yml --limit 3
```

-   **G1** reads drift in the forge. `plan` is `pulumi preview
    --refresh` (framework/pulumi.md §3.3). A preview against this
    backend takes no lock, keeps no snapshot and records no history: in
    `pkg/backend/diy/backend.go`, `Preview` locks nothing, and `apply`
    persists only when the run is not a dry run. The refresh is reads at
    GitHub. It decrypts `githubAdminToken` under the operator
    passphrase, which the driver acquires.
-   **G2–G4 and G6** are GET requests (`gh api` sends one unless given a field) and
    `gh run` reads.
-   **G3** lists secret names, never values.
    A `ZEROTIER_IDENTITY` on `dns` and on `physical-plan` means the next
    push to `main` applies `dns` (§3).

#### H — the homelab host

```sh
# H1
(cd ~ && GIT_OPTIONAL_LOCKS=0 yadm status --porcelain -- .config/aconfmgr .config/containers/systemd .config/systemd/user)
# H2
systemctl list-units --all --no-pager 'qbittorrent-nox@*' 'k3s*'; systemctl --user list-units --all --no-pager 'seedwatch*' 'thread-dashboard*' 'kluster-state-backend*' 'check-gateway*' 'gateway-backup*' 'dmarc-check*'
# H3
virsh -r -c qemu:///system list --all; virsh -r -c qemu:///system pool-list --all --details
# H4
ip -6 -brief address show | awk '$1 ~ /^zt/'
```

-   **H1** prints nothing when every tracker edit on the host is
    committed. `GIT_OPTIONAL_LOCKS=0` keeps `status` from rewriting the
    index.
-   **H2** is a read verb. Its patterns are quoted, since `nullglob`
    in `zsh` drops an unquoted glob that matches no file.
-   **H3:** `-r` opens a read-only connection. No worker domain and no
    pool in `fast/kluster` may exist before `physical` is applied
    (physical/homelab-host.md §4).
-   **H4** is the homelab member's own view of the IPv6 addresses
    Central's RFC 4193 and 6PLANE modes derive from the network id and
    its node id: one `fd`-prefixed address for the first, one
    `fc`-prefixed for the second, beside the link-local. It stands in
    for Z2's `v6` until Z2 is taken again, and it says nothing about
    other members.

#### S — the retirement sweep

```sh
P='…'   # the moved thing's names and the old paths' verbs, as one extended regular expression
# each place's revision: one from before the retirement, then its head
R_CODE='…' R_OPS='…' R_CONTAINERS='…' R_YADM='…' R_HERE='…'
# S1
git -C ~/kluster-code grep -n -I -i -E "$P" "$R_CODE" -- ':/'
git -C ~/homelab-ops grep -n -I -i -E "$P" "$R_OPS" -- ':/'
git -C ~/homelab-containers grep -n -I -i -E "$P" "$R_CONTAINERS" -- ':/'
(cd ~ && yadm grep -n -I -i -E "$P" "$R_YADM" -- ':/')
git -C ~/kluster grep -n -I -i -E "$P" "$R_HERE" -- ':/' ':!docs/rfc/' ':!sdks/'
# S2
{ systemctl list-unit-files --no-pager; systemctl --user list-unit-files --no-pager; podman ps -a --format '{{.Names}} {{.Image}}'; } | grep -i -E "$P"
```

-   **Each command runs twice.** First at a revision of its place from
    before the retirement, or for S2 before the removal, where it must
    print a line: that run is its positive control. Then at the head,
    `main` for this repository, where what it prints is what the
    retirement has left. A place that never held a piece takes, as its
    control, a string known to be there.
-   **`-- ':/'` is not optional.** `git grep` searches the current
    directory and below unless a path given after `--` names the top of
    the tree, and it exits 1 with nothing printed when that subtree
    holds no match. yadm's work tree is `~`, so a `yadm grep` run from a
    directory below it reads that directory alone. aconfmgr's
    configuration is not a repository of its own: it is tracked in yadm,
    and the yadm line reads it.
-   **This repository leaves out** `docs/rfc/`, whose bodies keep the
    words they were decided in (framework/rfc.md §5.3), and the
    generated `sdks/`.
-   **S1** is `git grep` on a revision, which reads the object store
    and writes nothing. **S2** is the list verbs of `systemctl` and
    `podman`, through `grep`.

#### Z — ZeroTier Central

```sh
# Z1
sudo zerotier-cli -j listnetworks | mise x -- jq '.[] | {nwid, name, assignedAddresses, routes, dns}'
h="$(sha256sum Pulumi.physical.yaml)"; ZT="$(mise x uv -- uv run ci-stack physical config get zerotierApiToken)"; N="$(mise x uv -- uv run ci-stack physical stack output overlay_network_id)"; [ "$h" = "$(sha256sum Pulumi.physical.yaml)" ] && echo "stack file unchanged"
# Z2
printf 'Authorization: token %s\n' "$ZT" | curl -sS -H @- "https://api.zerotier.com/api/v1/network/$N" | mise x -- jq '{name: .config.name, mtu: .config.mtu, rulesSource, routes: .config.routes, dns: .config.dns, pools: .config.ipAssignmentPools, v6: .config.v6AssignMode}'
# Z3
printf 'Authorization: token %s\n' "$ZT" | curl -sS -H @- "https://api.zerotier.com/api/v1/network/$N/member" | mise x -- jq -r '.[] | [.name, .nodeId, .config.authorized, (.config.ipAssignments // [] | join(","))] | @tsv' | sort
# Z4
mise x uv -- uv run python -c 'from kluster.conventions import overlay; [print(m.name, getattr(m, "node_id", None) or "-", m.address, sep="\t") for m in overlay.ROSTER]' | sort
```

-   **Z1** is the homelab member's own view, through a list verb.
-   The `config get` ahead of Z2 decrypts one value under `physical`'s
    passphrase, guarded the way U6's are, and the `stack output` beside it
    prints the network's id, which is no secret, out of the stack's state.
-   **Z2 and Z3** are GET requests to Central's v1 API, at the host and
    with the `token` header that ZeroTier's documentation of that API
    gives, the form the runbooks of physical/gateway.md and
    physical/gateway-cutover.md send. The token reaches `curl` on its
    standard input, where the shell's own `printf` writes it, rather than
    on its command line.
-   Z3 against Z4 says whether Central agrees with the roster.

#### O — OCI and B2, in their consoles

Neither has a read-only client among the tools `mise.toml` pins.

-   **O1:** in the home region, compartment `kluster-physical` holds no
    instance, network, load balancer or volume, and compartment `kluster`
    holds the appliance.
-   **O2:** B2 lists neither bucket of R8.
