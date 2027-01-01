# Gateway (UDM)

The UDM-SE as a system: the home site's router, firewall, ZeroTier
terminator, and host of the nspawn container services. This document owns *how the
machine delivers* what the cluster design demands of it; the demands
themselves live in cluster/ (BGP peering and the `lan` pool —
architecture.md §3.4; full desired-state absorption — architecture.md §5.2; overlay
termination — architecture.md §5.3) and the declaration mechanics in
declarative/physical.md §4.

## 1. Roles on the box

-   **Routing**: inter-VLAN routing for the home networks — br0 = the
    untagged server LAN 192.168.80.0/24, br2 = IoT 192.168.90.0/24,
    br5 = container VLAN 10.0.5.0/24, and the **cluster VLAN, id 7,
    192.168.70.0/24**, whose only residents are Talos nodes (static
    addresses, no DHCP server on it). The cluster VLAN is the one
    network object the cluster brings with it, declared through the
    unifi provider alongside the firewall rules
    (declarative/physical.md §4). On top of that, **BGP peer for the
    `lan` pool** (192.168.71.0/24 + its ULA /64), learned from the
    homelab worker VM at its VLAN-7 address.

    **Site addressing.** No rule derives an IPv4 subnet from a VLAN
    id: each subnet is a decision recorded on its network
    (`conventions.site`).

    | Network | Bridge | VLAN | IPv4 subnet |
    | --- | --- | --- | --- |
    | Server LAN | br0 | untagged | 192.168.80.0/24 |
    | IoT | br2 | 2 | 192.168.90.0/24 |
    | Container | br5 | 5 | 10.0.5.0/24 |
    | Cluster | br7 | 7 | 192.168.70.0/24 |

    A network that advertises a unique-local prefix takes the /64 out
    of the site's ULA prefix that repeats the third octet of its IPv4
    subnet (`ula_subnet`). The cluster VLAN advertises none: it carries
    the delegated prefix alone. **A network on the site's delegated
    prefix holds the /64 the firmware assigns it**, and the prefix is
    the ISP's: the `physical` run reads both off the device, the /64 as
    the PD lease's line for the network's bridge (§4.2). The
    controller's per-network `ipv6_pd_prefixid` does not reach the
    device on UniFi OS 6.0.17. The network configuration the device
    applies, `/data/udapi-config/udapi-net-cfg.json`, carries no
    prefix-id field for any bridge, only the size of the /64 and the
    WAN interface it is taken from, and the device numbers the
    bridges' /64s itself, in order
    ([Aetf/kluster-ops#760](https://github.com/Aetf/kluster-ops/issues/760)).
    So no network's id is declared here, the cluster network's
    included. The `lan` pool's 192.168.71.0/24 is no VLAN and never becomes a network
    object (§4.1); it is numbered next to the VLAN it is announced
    from, which keeps the pair legible at a glance.
-   **nspawn container services**, one **machine** each: caddy, AdGuard
    ×2 (alice/bob), and the **ZeroTier member container** (§2) as the
    fourth. A pin is a whole image reference,
    `<repository>:<tag>@sha256:<digest>`, and **the device pulls it
    itself**: the push hands the box `repository@digest` over the same
    session that writes its files, the box copies that manifest out of
    the registry by digest and unpacks it into a tree beside the one it
    is running, and neither the bytes nor the code that understands
    them passes through the runner. Digest verification and layer
    semantics are then the device's stock tooling rather than this
    program's, which is why that tooling is part of the package set the
    boot chain reinstalls (§1.2). Which repository publishes a given
    build stays this repository's decision — the stack checks each pin
    against it and refuses a mismatch by key, so the two resolvers
    cannot drift onto two different images. The tree is derived state
    the push replaces whole and never edits, so nothing worth keeping
    lives in it — a service's writable state is bind-mounted from
    beside the tree instead, which is also what makes a rootfs bump a
    software swap rather than a new identity.

    **The marker beside each tree names the manifest digest**, which
    is the pin and not a checksum of the tree lying next to it. A
    reviewer running `sha256sum` on the device should expect the two
    to differ: what the marker asserts is provenance — these bytes
    came from that image — and it is withdrawn when the push that
    wrote it did not finish converging, so a half-applied machine is
    work the next preview still sees.

    **A machine says what it is in its own settings file**, and the
    unit that runs it is `systemd-nspawn@.service` — systemd's own
    template, instanced by machine name. There is no unit per service
    to write, install or retire, and no place for this program to
    choose a start order: what a settings file carries is the bridge
    the machine attaches to (or, for the member in the host's network
    namespace, the canceling of the virtual ethernet pair the
    template would otherwise give it), the binds it needs, and the
    environment its image reads. The ZeroTier member's tunnel device
    is one of those binds, which is also its assertion: nspawn refuses
    to start a machine whose bind source is missing, so an absent
    `/dev/net/tun` is a machine that failed with a reason rather than
    a daemon that logged it could not open the device and went to
    sleep. No machine names another: caddy proxies to the resolvers at
    request time, not at start time, and the ZeroTier member carries
    the management session rather than the others' traffic.

    **What a settings file cannot say, a drop-in on that machine's
    instance of the template unit says.** A settings file describes the
    container; a restart policy and an ordering on a bridge describe
    the *unit*, and the unit is shared by every machine on the box. So
    each machine carries one drop-in, delivered under the unit sources
    like any other piece of the unit store (§1.2), and it carries two
    statements:

    -   **`Restart=always`, with a five-second delay.** Without it a
        machine that died would stay down until the next boot or the
        next push converged it. `always` rather than `on-failure`
        because a container that exited cleanly is still a service
        that is meant to be running.

        **A machine that cannot start retries every five seconds, and
        nothing here stops it.** Two starts in any ten seconds stay
        inside systemd's default start rate limit, so it retries
        instead of settling in `failed` for somebody to find, until
        the unit is stopped. That is the trade: a condition that
        clears itself — a bridge that arrives late, a control group
        that has not emptied yet — is recovered from with nobody
        watching, and the price is a loop that is loud in the journal
        rather than a service that gave up. It is not silent, because
        the push that delivered the machine held it to reaching active
        and failed red when it did not (§1.1).

        **What is not a restart is a deliberate stop of the unit.**
        `systemctl stop` on the machine's unit ends the loop, and a
        restart policy does not act on it — which is what the push and
        `machine-rollback` do. `machinectl terminate` is meant to be
        the third, by asking systemd to stop the unit the machine runs
        as, which is what `--keep-unit` makes it.

        **Which side of systemd 258 this box is on is measured**, and
        it is the older one: `systemctl --version` says
        `systemd 257 (257.13-1~deb13u1)` — measured on the device
        2026-11-18, on UniFi OS v6.0.17, whose base is Debian 13 — so
        `terminate` here stops the unit, which is the route above.
        Reading upstream, since this box is not there: from 258
        machined records that the payload sits in a control group below
        the unit's own, and `terminate` sends `SIGTERM` to
        `systemd-nspawn` itself instead — the container goes down with
        it, the unit exits, and the machine comes back. A firmware
        whose systemd is 258 or later is what would move this verb, and
        `gateway-health` reads `systemctl --version` against the side
        of 258 the program declares, so a firmware that crosses it is a
        finding (§1.6).

        **The device's shells**, measured on the device 2026-11-18, on
        UniFi OS v6.0.17 (`/usr/lib/version` reads
        `UDMPROSE.al324.v6.0.17.7bcad58.261103.1126`):
        `/etc/debian_version` reads `13.7`; `/bin/sh` resolves to
        `/usr/bin/dash`, since `/bin` is a link to `usr/bin` on this
        base, and that is the `dash` package at `0.5.12-12`, which runs
        the device's `#!/bin/sh` scripts; and root's login shell is
        `/bin/bash`, which runs a command sent over root's SSH session.

        **`Gateway` declares this base as `DEVICE_BASE`**: the Debian
        release, the version of the `dash` package, what `/bin/sh`
        resolves to, and the side of systemd 258 above; beside it,
        `gateway-health` checks that `python3` (`3.12+`) is present for
        `kluster-ddns`. `gateway-health`
        reads each against the device (§1.6), and a mismatch is "The
        device's base moved" (§3). `mise.toml`'s `http:dash` pin
        installs the amd64 build of the `dash` package at the declared
        version, which a test holds it to, so the suite runs the device's
        `#!/bin/sh` scripts under the device's own package. Root's login
        shell is not among these facts, and neither is the firmware's own
        release. The login shell goes unread because what reaches it is
        held portable: the suite runs the commands the push sends under
        dash on CI, so any POSIX shell in that place runs them (the
        docstring of `src/kluster/providers/device_files/ssh.py`).

        **The `machinectl` verbs below are derived from systemd's and
        s6's sources rather than measured on this device**, which is
        the opposite of the reading in §1.3 and is marked because the
        difference matters at 2am; what settles them is listed after
        them. `machinectl poweroff` is not `terminate`: it signals
        the container's PID 1, which these images' s6 does not act on.
        It sends
        `SIGRTMIN+4`, s6 handles no real-time signal, and a signal a
        container's PID 1 has no handler for never reaches it from
        outside the namespace — so `poweroff` is expected to do
        nothing at all. `machinectl reboot` is the verb expected to
        bounce a machine: it sends `SIGINT`, s6 reboots on that, and
        `Restart=always` brings the machine back whatever exit status
        the reboot path produces. That verb rests on s6 keeping its
        own `SIGINT` handler, which a non-zero
        `S6_CMD_RECEIVE_SIGNALS` in a machine's environment takes
        away — s6-overlay's `stage0` renames the `.s6-svscan` handlers
        aside and installs a forwarder instead. So the variable is
        refused where a machine's settings are rendered: a declaration
        carrying it fails to render rather than producing a machine
        this verb no longer bounces.

        **What the soak settles**, recorded in §1.3's form — the
        reading, the date, and the firmware it was taken on. Against
        **one** resolver while the other serves:
        `machinectl poweroff adguard-bob`, then `machinectl list` and
        `systemctl show -p NRestarts systemd-nspawn@adguard-bob.service`
        a few seconds later; then `machinectl reboot adguard-bob` and
        the same two readings again. Expected is no change at all from
        the first verb and a restart count raised by one from the
        second. Whatever is seen is what gets written down, because
        that is the reading the paragraph above is replaced by.

        The marker is not caution for its own sake. Reasoning from
        upstream has been wrong on this firmware more than once, each
        time in a way the documentation did not hint at: the routing
        suite ships in the image with no unit of its own, and runs only
        as the controller's children (§1.3).
    -   **`After=` the bridge's device unit**, for the three machines
        on the container VLAN. It is ordering and nothing else: a start
        systemd queues while the bridge is coming up waits for the
        bridge, and a bridge that is simply absent holds nothing back —
        the machine fails to start and the restart policy above retries
        it until the bridge is there. The device unit is the escaped
        `sysfs` path of the interface,
        `sys-subsystem-net-devices-br5.device`; systemd has one for
        every network device `udev` tags, which it does by default, so
        this is a unit that resolves. A device *node* has no such unit,
        which is why the ZeroTier member's tunnel device is a bind
        nspawn refuses to start without rather than a dependency its
        unit could name. The machine in the host's network namespace
        has no bridge and names none.

        **No `BindsTo=` on that device unit, deliberately.** A binding
        would stop the machine when its bridge went away, and nothing
        on this device would start it again: systemd's dependency stop
        is not a restart trigger, so `Restart=always` cannot act on it,
        and the bridge watchdog below wakes on `vb-*` link events and
        skips while the target bridge is absent, so a bridge that comes
        back wakes nothing. A machine stopped that way would return
        only on the next boot or the next push. The trade is accepted
        in the direction that fails quietly: a container whose bridge
        vanished is a container talking to nothing until the bridge
        returns, and that costs less than a service that is down with
        no route back up.

    **The bridge watchdog is what watches a running machine's
    attachment** (§1.2), and the failure it answers is an interface
    that fell off a bridge that is still there: on this firmware a
    container's `vb-*` interface can come back detached after a
    restart, and that is a state systemd has no view of — the machine
    is active, the bridge's device unit is active, and the container is
    talking to nothing. So the watchdog re-attaches it, to the bridge
    the machine's settings file names. It finds a port's machine by the
    port's name where nspawn left that whole, which it does for a
    machine's name of up to 12 characters, and otherwise as
    `gateway-health` does (§1.6), from the machine's own end of the
    pair. A port no machine is found for keeps the master it has, or
    none, since a guessed bridge could be another machine's, and is
    looked at again every few seconds until its machine is found. A
    bridge that disappears entirely is a different failure, and one
    nothing here answers.

    **The images are Alpine with s6-overlay, not systemd**, which
    decides what a settings file may say. It boots what the image ships
    at `/sbin/init`; readiness is nspawn's own message rather than one
    the guest never sends; a member is stopped with `SIGKILL`, because
    s6 returns from anything gentler with supervisors still holding the
    control group against the next start; and whatever a member has to
    be told arrives as **environment variables in its PID 1**, which is
    the only channel its startup scripts read. The AdGuard pair take
    their address that way (address, router and the SLAAC token, read by
    the image's own network setup before the resolver it guards may
    start). The address is configured rather than leased because the
    resolvers are what the leases name as their servers, so a resolver
    that waited for a lease would be waiting on itself, and the
    controller manages no clients on the device's own bridge, so it
    could not reserve the address either. The IPv6 half is a token, the
    interface identifier spelled from the IPv4 address, so under
    whatever prefix the router advertisements carry the resolver's
    address is that prefix with `::<IPv4 address>`: only a prefix moving
    moves it, and its two addresses read as one host. Caddy takes its
    address the same way: its image carries that same network setup, the
    proxy is ordered after it, and that setup exits non-zero when the
    addressing is not in its environment — so the address the census
    holds for the proxy is the address it answers on, the one a rewrite
    has to name, rather than one the design merely intends, and a
    machine that failed to deliver it stops the proxy instead of
    starting it somewhere else. The ZeroTier member is told nothing
    through its environment: it is host-networked, and what it needs of
    its machine is the tunnel device, the state directory that is its
    identity on the overlay, its own settings, and its settings on the
    network. Each is a file declared into that directory. An initial
    state names the network it joins, `networks.d/<network id>.conf`,
    placed before the daemon's first start and the daemon's own from
    then on. At start the daemon joins exactly the networks such files
    name, and nothing else in the image joins one; the id is
    `conventions.overlay.NETWORK_ID`, a copy of what `physical` exports
    as `overlay_network_id`, kept for this file's name and the settings
    file's below (§2.5). The file is empty: the daemon asks its
    controller for the configuration when what it finds there does not
    parse, and writes what it is sent into the same file, which is why
    that file is an initial state rather than a mounted one. Its
    settings on that network, `networks.d/<network id>.local.conf`
    (§2.2), are a mounted file bound read-only over the state directory,
    this program's on every deployment. The daemon reads that file when
    the network comes up and at no other time, and the content stamp
    restarts the machine when the file changes (§1.1). The daemon writes
    the file only when its control API is asked to change a setting,
    which is what `zerotier-cli set` and a repeated `zerotier-cli join`
    send, and deletes it only when it leaves the network. Against a
    read-only bind both fail while the daemon carries on, so a setting
    changed by hand lasts until the machine next starts, and the
    declaration is what it starts with. Its own settings, `local.conf`
    at the root of that directory (`container.OVERLAY_DAEMON_SETTINGS`),
    are a mounted file on the same terms. They pin the daemon to one UDP
    port, `conventions.overlay.UDM_PORT`, the port the census admits to
    the device from the internet (§4.2 rule 7). `primaryPort` is that
    port, and the daemon exits rather than bind another when the bind
    fails. There is no UPnP or NAT-PMP mapping, since the daemon holds
    the WAN address itself, and with it no tertiary port, and no
    secondary port: `allowSecondaryPort` off binds none at start, and
    `secondaryPort`, set to that same port and never bound, is what
    keeps the daemon from binding a random one after an outage, a path
    that asks only whether `secondaryPort` is set. Setting it makes the
    daemon log
    `WARNING: using manually-specified secondary and/or tertiary ports. This can cause NAT issues.`
    whenever it reads the file, which is expected and harmless: the
    gateway is behind no NAT. The daemon binds its ports when it starts,
    so a change restarts the machine through the same content stamp. Its
    one write of that file, its control API's `POST /config`, fails
    against the read-only bind, and nothing on the device sends it. Each
    bind lands inside the state directory's own bind because nspawn
    mounts a machine's binds in the order of their targets, a directory
    before what is under it (`custom_mount_prepare_all` in systemd 257,
    the device's). Mounting one leaves an empty file at its target in
    the state directory, after the initial state is placed, and the
    daemon reads an empty file as its defaults.

    **Host-networked is a requirement rather than an accident**, and it
    is written here because it is easy to lose in a refactor: the
    daemon creates an interface when it joins and this box routes
    through that interface, and an interface created inside a private
    namespace is invisible to the router that has to use it — the
    member would join and route nothing. The declaration states it by
    giving that one service no address: no address means no bridge, and
    a machine with no bridge is the one whose settings cancel both the
    virtual ethernet pair and the user namespace the template unit
    would otherwise give it — `CAP_NET_ADMIN` inside a user namespace
    does not reach the interface the host has to route through either.

    **A resolver machine serves two ports: its interface on 80 and DNS
    on 53**, so nothing else inside one may claim 80. The interface's
    port is the appliance's rather than this program's, and the
    declaration follows it. Both instances bind their interface there,
    the window carries each instance's live configuration into its
    machine directory whole, and the listen address the `dns` stack
    declares is applied only by the first-run setup of an instance that
    has no configuration (declarative/dns.md §3) — so an instance that
    already has one never reads the declaration, and declaring another
    port would describe a listener that does not exist. Declaring the
    port the appliance answers on is also what keeps the window free of
    a write into a state directory this program does not own. Every
    declaration naming that interface takes the same convention
    (`conventions.gateway.ADGUARD_API_PORT`) — each instance's vhost,
    the flow rule that admits the `dns` stack's runner (§2.3), and the
    endpoint and the listen address that stack declares — and tests
    hold them to one value.

    **A resolver machine is given no configuration.** An instance
    whose state directory holds no `AdGuardHome.yaml` starts in first
    run, and first run is what the `dns` stack's setup configures: it
    makes the account and binds the listen addresses through the
    instance's own wizard, on every address of both families, and then
    writes the rest of the configuration through the API, the zones
    forwarded to the device's own resolver included
    (declarative/dns.md §3). So a resolver machine has no initial state
    (§1.1): a configuration file placed in its empty state directory
    would be one with no account in it, which the setup refuses until
    the instance is reset. A new instance, or one rebuilt after the
    device was lost, answers no DNS until that stack's run sets it up
    (§3). A running instance keeps its configuration across a digest
    bump, because its state directory is bind-mounted from the device
    and outlives the tree.

    **An older release does not start on the file of a newer one.** At
    its first start, a release whose configuration schema is later than
    the file's rewrites the file, and an older release refuses it from
    then on: the program ends and the image's supervisor starts it
    again, every second, while the machine stays active. So neither the
    push that takes such a pin back nor `machine-rollback` brings the
    resolver back by itself, and the push does not fail (§1.1). The
    file of before is put back with the tree: "A resolver's release
    taken back" (§3), whose copy is made before the pin moves.

    **Which resolver a container asks is a fact about this site, not
    about the image**, so where it differs from the image's own default
    it arrives as a mounted file. The reverse proxy is the case that
    has one: this device's own resolver, which is not the AdGuard pair
    the proxy fronts. It runs on this same device, so no other machine
    has to be up. Exactly one entry: the proxy asks a second server only
    after the first has failed it, and what waits on an answer here is
    asked again: an issuance that fails is retried, and the list of §1.7
    is fetched anew on its next request.

    That one resolver answers everything the proxy names. Every upstream
    behind its vhosts is an address, so it is asked for the source of
    the list of §1.7, GitHub's API, and for issuance: the registrar's
    API, the ACME directory, and — for a DNS-01 challenge — the zone the
    name being issued for belongs to and that zone's name servers.
    **What it is not asked is the challenge record.** No site block names a resolver of its own, and with none
    named the client takes the name servers it just discovered and
    queries each of them directly for the `_acme-challenge` record, so
    the check reads authoritative data and no forwarder's cache sits in
    that path. Naming a resolver is what would put one there: given
    one, the client asks that resolver's cache instead, which holds the
    negative answer it gave before the record was written for the
    zone's negative TTL.
-   **Zone firewall**: UBIOS zone-based firewall, declared through the
    bridged filipowm/unifi provider (architecture.md §5.1), each pair's
    order aside (§4.2). Target state: §4.
-   **ZeroTier router**: the home side's overlay terminator (§2), and
    the one member declared to route between the overlay and the home
    LANs (`conventions.overlay.MANAGED_ROUTES`).
-   **Its own TLS issuer**: caddy serves the box's vhosts (the UniFi
    console, both AdGuard UIs) under public-zone names and issues their
    certificates itself over ACME DNS-01, rather than consuming
    cert-manager's — the gateway's TLS has to keep renewing while the
    cluster is down or mid-rebuild, and pushing certificates from the
    cluster into the device would invert that dependency
    (declarative/dns.md §4). The credential that buys it is a **third
    Cloudflare token, zone-scoped and minted from the Cloudflare seed**
    (credentials.md §3), delivered as a **device secret**
    beside the nspawn units and read by nothing else. It is separate
    from cert-manager's DNS-01 token on purpose: two issuers that must
    survive each other's outage do not share a credential, and the
    device holding one of them is the one machine the cluster cannot
    re-seal.

    **The gateway's bare name redirects to the console.** Asked for
    `gw` over plain HTTP, the proxy answers with a redirect to the
    console's vhost, the path kept (`conventions.gateway.CONTROLLER_BARE_NAME`),
    so a browser that is given the bare name ends at the name with a
    certificate. No certificate can cover a bare name, so over HTTPS the
    proxy refuses `gw` as it refuses any name it holds no certificate for.
    The resolvers answer `gw` and `gw.h.ucw.phd` with the proxy's
    address (`10.0.5.180`) first and the gateway's own container-VLAN
    leg (`10.0.5.1`) second, on every client network (declarative/dns.md
    §3): a browser dials the first address and lands on the proxy's
    redirect to the console, while SSH receives an immediate refusal on
    port 22 at the proxy and falls through to the gateway's shell.

    **The ACME account is named rather than found.** The proxy's
    configuration carries a contact address
    (`conventions.gateway.ACME_CONTACT`), which is the key the account
    in its state directory is loaded by. The value is not free: any
    other address misses that account, registers a fresh one, and
    abandons the one carried onto the device
    (gateway-cutover.md §1). With no address at all the proxy takes the
    newest account directory in storage instead of naming the one it
    means. **The proxy logs at debug level permanently**, because that
    is the only level at which the issuance path names the servers a
    propagation check asked — which is what reading an issuance depends
    on (gateway-cutover.md §5). **Its admin endpoint is off**: nothing
    reconfigures the proxy through it, since a change to its
    configuration restarts the machine (§1.1), so the endpoint would be
    a listener with no user, and the proxy takes no reconfiguration at
    run time.

### 1.1 A machine, and what decides a restart

Everything a container service is lives in **one directory per machine**
under `/data/custom/machines`, the persistent root a firmware update
leaves alone: the root filesystem tree, the digest marker naming the pin
it came from, the writable state bind-mounted into the container, the
`<name>.nspawn` settings file, the content stamp, whatever files that
machine mounts, and — under `initial-state/`, laid out as the state
directory it is copied into — whatever it is given as initial state. A
machine can therefore be read, moved or deleted whole, and nothing about
a service is left somewhere else when the service goes.

**Two scripts of the boot chain make any of it take effect**, and
they are deliberately the only mechanism. `30-nspawn-units.sh` mirrors
each machine's settings into `/etc/systemd/nspawn`, where the template
unit reads them; `40-machines.sh` links each machine's root filesystem
into `/var/lib/machines`, enables that machine's instance of
`systemd-nspawn@.service`, installs an initial state into a state
directory that has never held one, and restarts a machine whose
definition moved. Both run at boot, when nothing else is present and
this program is not reachable, and both run again as the post-apply
hook of every file a machine is made of — so the path that recovers a
device is the path every apply exercises, and it cannot rot unnoticed.

**Neither script is given a list of machines.** What machines exist is
what the push left on the disk: a machine is a directory under
`/data/custom/machines` holding a regular file at `<name>/<name>.nspawn`,
and both scripts key on that one fact, so what is mirrored and what
`40-machines.sh` takes for a machine cannot be two different sets — and
neither can the declaration and a list delivered beside it, because
there is none. Every other per-machine fact is read the same way, off
that machine's own directory: what its content stamp covers, and the
initial state a machine that has never run starts from. A directory with no settings
file is not a machine and is skipped, which is what keeps a
half-migrated or hand-made sibling directory from being started; a
machine whose settings file went away is one that is no longer
declared, and is disabled and unlinked. A machine
whose root filesystem has not landed yet is skipped rather than fatal,
because on the push that creates one its files arrive before the tree
does. The kind is the test and not the name: something at the settings
path that is not a regular file is a machine the push has not finished
with, and it is neither read nor started, because both scripts run at
boot with nobody watching and a read that waits on a named pipe would
hold the boot chain there.

The set is **unordered**: which machine is actuated when is a
push-time constraint, expressed in the deployment graph where the
session and the resolvers are (below), and at boot there is nothing to
order. What is fixed
is the order *inside* one machine's stamp — `40-machines.sh` runs under
`LC_ALL=C`, because a checksum is over a byte sequence and a glob's
order is the collation's, and a script run both from systemd at boot and
over an operator's session would otherwise stamp one unchanged machine
two different ways and bounce it on every alternation.

**A service is restarted only if a file that defines it changed**, and
that is why the health of a service here is decided by *files* rather
than by a probe. The **content stamp** is a file in the machine's
directory holding a checksum over everything that defines it — its
settings file, the digest marker of its root filesystem tree, and every
other regular file in the machine's directory, which is what that
machine mounts — leaving out the stamp itself and a write a push still
has in flight. That set of paths is the machine's **stamped set**, a
shape of the directory rather than a list anything carries; the stamp
is the record of what was last acted on, and comparing the two is how
the script tells intended content from pushed content without asking
the service anything about itself. An unchanged stamp plus an active
machine means nothing to do. The initial state is outside the set by
construction — it sits in a directory of its own, and the stamp walks
files — because a machine that has run once owns its state, and a
change to its initial state is never a reason to bounce it.

The stamped set names the root filesystem's **digest marker** rather
than the tree, because walking a root filesystem to learn it has not
changed costs more than the restart it would save. The two
marker-shaped files are not the same thing: a **digest marker** is
written by the push and records which published artifact a tree came
from, while a **content stamp** is written by that script and records
what it last acted on. The first is an input to the second.

**A push that leaves a machine down fails, and a bad tree goes back.**
Converging is not evidence that a machine runs, so every file's
post-apply hook asks systemd whether that machine reached active, and
**exits non-zero** if it did not. The root filesystem's own hook does
more first: it swaps the machine's root filesystem back to the tree
this push displaced — the push leaves it beside the live one until the
next push clears it — takes away the digest marker, which is now a
claim about a tree the device no longer runs, and restarts the
machine. Only that hook swaps. The tree is the one thing on the device
with a displaced copy beside it; a configuration file's hook that
swapped it would replace a tree that had nothing to do with the
failure and leave the bad configuration in place, for the next push to
re-apply. Either way the resource fails: the apply is red, the next
preview still has the work to do, and the operator finds a failed push
rather than a resolver that has been down since a push that reported
success. The same swap is a one-command tool
(`machine-rollback <name>`) for an operator over any transport,
including the LAN door when a bad push took the overlay down. It
refuses when there is no displaced tree to go back to, which is the
honest answer outside that window.

Nothing on the device rolls back autonomously, and that is a decision
rather than an omission: a device that reverted on its own while this
program still declared the rejected pin would be a second convergence
authority, and the very next apply would push the tree the device had
just rejected.

**One machine is actuated last, and that is a fact about the deployment
rather than about the device.** The apply reaches the box over ZeroTier,
and the overlay daemon carrying that session is one of the machines
being updated, so restarting it cuts the path under the session that
asked for the restart. The session outlives that cut, which is one of
seconds: it is given up after some two minutes of silence
(`KEEPALIVE_COUNT` in `providers/device_files/ssh.py`). It may not
outlive a cut of more than a minute, nor a device that lost its sessions
in the meantime, as one that rebooted has: an operation then fails,
whether it was under way or began in the silence, and a second run goes
on from there. Three things make that safe. Nothing restarts that did
not change, without which every apply would cut its own path. The
machine carrying the session is ordered behind **every other child of
the gateway component** in the deployment graph — not merely behind the
other machines, because once the device is a member any resource's
session may ride that tunnel — which is where a push-time constraint
belongs; the script itself carries no order at all, since at boot there
is no apply in flight and nothing to protect. And an apply that dies
there fails its own resource: every step is idempotent and that
machine's stamp has not been written yet, so the retry finds the work
already done. During a first bring-up there is no overlay to sever — the
container that will carry it is the thing being delivered — and the
session runs over the device's LAN address instead (§2.5).

**The resolvers are actuated one at a time, in the order the
declaration lists them.** One change moves every resolver's pin, and
machines with no order between them restart together, leaving the site
with no resolver for as long as the restarts overlap. So each resolver
machine is ordered behind the one declared before it — bob behind
alice, and a third behind bob — and every file of the later machine
waits for every file of the earlier one, each of which runs the hook
that restarts that machine where its definition moved and then holds
it to having come up (above). What that buys is exactly what the hook reads: the next
resolver starts moving once systemd reports the one before it active,
not once that one answers on port 53. A strict guarantee would take a
hook that waits for an answer there. The proxy is not in the chain: it
fronts the resolvers' interfaces rather than answering for names.

### 1.2 The persistence mechanism: the boot chain and the custom root

Under everything above sits the mechanism that makes any of it survive a
firmware update, and it is declared by this program rather than pushed
by hand. It occupies two roots:

-   **`/data/on_boot.d`**, whose path is not a choice made here: it is
    compiled into the `ExecStart` of `udm-boot.service`, the upstream
    unit this repository carries, which runs every file in that
    directory in numeric order.
-   **`/data/custom`**, which is this program's: `bin/` for
    executables, `units/` for unit-file sources, `network/` and
    `networkd.conf.d/` for the sources of `systemd-networkd`'s
    configuration, `dpkg/` for the offline package cache,
    `dpkg.base/` for the firmware base it is resolved against and
    `dpkg.history` for the package step's record of its installs, plus
    whatever directory a layer of the gateway asks for.

**Only `/data` is promised across a firmware update.** An update
wipes `/usr` and `/var` — every apt-installed package and the dpkg
records of them — and every update observed so far has carried `/etc`
and `/root` across, by a migration the vendor does not document.
Only the start of the boot chain relies on that migration:
`udm-boot.service` and its enable link are in `/etc/systemd/system`,
and the chain cannot put back the unit that runs it — the paragraph on
that unit below is its recovery. Everything else this program needs
off `/data` is put back from `/data` by the chain at boot, which
converges nothing after an ordinary update and is load-bearing after a
major-version jump or a factory reset, where the migration may not
happen.

The mechanism itself is the files below.

**`udm-boot.service` is carried verbatim from upstream**, with the
commit it is pinned at in its own header, and it is delivered as a
*unit source* under `/data/custom/units` like any other. That makes a
wiped `/etc` recoverable by hand: the file the device needs is already
on the device, and copying it into place restores the chain that
restores everything else.

**`05-networkd.sh` delivers `systemd-networkd`'s configuration**, and
runs first in the chain. Each source under `/data/custom/network` and
`/data/custom/networkd.conf.d` whose live copy differs is copied into
`/etc/systemd/network` or `/etc/systemd/networkd.conf.d`, and once every
copy is done, a `networkd` that is running is restarted once
(`systemctl try-restart`) if anything changed. **A copy that fails means
no restart at all**: the script exits 1, the push that ran it fails, and
`gateway-health` names what the live directories lack, since a restart
onto part of the delivery could have `networkd` manage the machines'
ports with foreign management still on. A restart rather than
`networkctl reload`, because the reload reads the `.network` files
again and `networkd.conf` with its drop-ins only at start. A `networkd`
that is not running reads the files when it next starts, and is left
alone. The script knows nothing of what the files say: it delivers, and
`gateway-health` reads what `networkd` is left with (§1.6). It runs
first because it needs nothing the chain installs, and every later
script can restart `networkd` (a package upgrade) or create a link
`networkd` would act on (`40-machines.sh` starts the machines, whose host-side ports are such
links). So on a device whose update did not carry `/etc` across,
`networkd` starts under its defaults with no link to act on, and this
script puts both files back and restarts it before the first port
exists. A file this program stops declaring is removed by the delete of
its resource, which takes the live copy away and **never restarts
`networkd`**: a delete can only loosen what `networkd` is told,
loosening is never urgent, and a restart is the one act on this device that can cost
the firmware its policy routing (below).

**`10-packages.sh` reinstalls what a firmware update wiped**, in one
transaction, because packages version-locked to one another cannot be
resolved a package at a time. *Which* packages is data — the union of
what the layers above require, rendered into the script — and
everything else about it is mechanism. When apt succeeds, the script
refreshes the offline cache in `dpkg/`, the fallback for the
post-update boot where apt is unreachable. **The cache is what the
firmware base lacks for the set**: the set's closure as apt resolves it,
alternatives chosen as apt chooses them, against the dpkg database the
running firmware shipped. That database is saved as `dpkg.base/status`,
beside the firmware's release (`/usr/lib/version`) as `dpkg.base/release`,
on the boot that finds none of the set installed on a release the saved
base is not from, and before anything is installed: on the boot after a
firmware update, the live database is the firmware's own. Both halves of
that condition are needed. A boot cut short while dpkg unpacks the
install leaves the set's dependencies unpacked and none of the set
installed, and the boot after it, on the same release, must not take
that database for the firmware's; the release is written after the
database, so a boot cut short while recording records again. The base is
a directory rather than a file because apt takes its locks beside the
status file it is given. Every
refresh has apt download the set against that base
(`Dir::State::status`), so what survived on the live system changes
nothing about what is cached — and a push that grows the set is exactly
a boot on which the rest of the set survived. **apt downloads into a
directory of the script's own** — `dpkg.download` beside the cache,
emptied before each use and removed when the script exits — and never
into its shared `/var/cache/apt/archives`, where any other apt run on the
device leaves its debs. So a deb a vendor's tooling or a hand-run apt
left behind is neither cached nor installed from the cache. The download
replaces the cache whole, and only when apt fetched everything it
planned and the download holds a deb of every package of the set: a
failed download, or a base that lists part of the set as installed,
keeps the old cache and says so. The cache therefore holds what the
latest resolution named and never accumulates. A refresh against a base
also copies `dpkg.base/release` into the new cache before the swap, as
`dpkg/release`, so the cache names the base it was resolved against and
that name is replaced with the debs it describes.

**Until a firmware update's boot records a base, the cache is a
superset.** A device that has held the set since its last update has had
no such boot, and without a base what the firmware lacks is not known.
The refresh then downloads the set by name (`--reinstall`), keeps what
the install fetched, and carries over every package of the old cache the
download did not carry, so it never shrinks: a push that grows the set
keeps the dependencies of the packages that survived. A package is
carried at the version installed on the live system: an old deb of
another version — a package some apt run upgraded since it was cached —
is replaced by the installed version, downloaded with `apt-get download`,
because the set's debs arrive at the new version and would not configure
beside a dependency at the old one. A package the live system does not
run is carried as it is. A download that fails keeps the old cache, the
same rule as the refresh's, and fails the same way on every refresh
after it — typically because the archive no longer serves the installed
version — until the live package moves to a version the archive serves
or the next firmware update's online boot records the base. Until then
the cache stays as it was and does not follow a set that grows. The superset also keeps whatever else the
old cache held, which is what repairing it by hand once is for
([gateway-cutover.md](gateway-cutover.md) §5). The next firmware
update's boot records the base, and from then on the cache is exact.

The offline boot installs the cache in one `dpkg -i`, less the debs it
holds back (below). **A run succeeds when the set is up, and on nothing
else**: it exits 0 only when apt installed the set, or when dpkg
succeeded over the cache, and in either case every member of the set
reads `install ok installed` from `dpkg-query -W -f='${Status}'`
afterward. Otherwise, it names the members that are not installed and
exits 1. Neither tool's exit status is enough: a cache from before the
set last grew installs cleanly and still lacks a package of it, and an
apt that exits 0 over a member it left uninstalled fails the run even
where the cache then installs that member. A package an install cut
short left unpacked, or a failed maintainer script left
half-configured, is handed to dpkg like any other and replaced from the
cache at whatever version it was left at, so the offline install
repairs what an interrupted or failed run left behind.

**The base is the firmware that ran the last refresh**, and that is what
the closure means once an update changes the firmware. A networkless
boot after an update installs a cache resolved against the previous
firmware. **Where the new firmware ships a package of that cache at a
newer version, the firmware's stays.** That is `systemd` whenever
installing the set upgraded it, since `systemd-container` pins it
exactly, and any other firmware package that install upgraded. What
makes a package the firmware's is the saved base, recorded from the
firmware's own database on the update's first boot before anything is
installed: the script, not a dpkg flag, holds back a deb whose package
the base lists at a newer version than the cache's (`dpkg
--compare-versions`). A package installed at a newer version that the
base does not list came from an apt run, and is replaced from the cache
like any other. `--refuse-downgrade` and `--skip-same-version` are left
out on purpose. Under the first, dpkg refuses a downgrade of a package
it holds unpacked or half-configured as readily as of an installed one;
under the second, it skips an unpacked package at the cache's version
without configuring it. Either flag would keep exactly the leftovers the
cache is there to repair. The script names each deb it holds back with
both versions.

**So after a firmware update that ships a package of the cache at a
newer version, an offline boot fails.** What depends on the held-back
version is unpacked and not configured — `systemd-container`, and
`libnss-mymachines`, which pins `systemd-container` in turn — and the
run names those members, and the held-back packages, and exits 1. That
is the report ruling (a) of Aetf/kluster-ops#480 asks for, in place of a
boot that succeeds on a downgraded `systemd`. The next boot that reaches
apt installs the set against the firmware's version. A held-back package
the live system does not have installed — a firmware package an
interrupted upgrade left unpacked — stays as it is too.

**On the boot after a firmware update, the script waits for the
firmware's package restore before it touches dpkg.**
`ubnt-dpkg-restore.service` runs once, on that boot
(`ConditionPathExists=/boot/.fwupdate`), as a `Type=oneshot` unit ordered
after `unifi-core.service` and before the UniFi applications, with
`TimeoutStartSec=30min`. Its script, `/usr/sbin/ubnt-dpkg-restore`,
traps its exit with `cleanup`, which calls `restore_dpkg_lock`. That
function finds whatever holds `/var/lib/dpkg/lock` or
`/var/lib/dpkg/lock-frontend` with `fuser`, kills it with `kill -9`, and
removes the lock file; it does the same after any package whose restore
timed out (read on the device, Aetf/kluster-ops#746). A dpkg of
`10-packages.sh` still running at the restore's end is therefore killed,
which apt reports as `Sub-process /usr/bin/dpkg exited unexpectedly`,
and no wait on the lock prevents it, since the restore kills the holder
whoever it is. So a run that finds part of the set missing, while the
restore can still kill, first runs `systemctl start
ubnt-dpkg-restore.service`. The restore can still kill while
`/boot/.fwupdate` is there or the unit is `activating`: the mark proves
the update's boot only until the restore's job begins, and nothing the
device holds says when the mark goes (`/usr/sbin/ubnt-dpkg-restore`
mentions it only in a comment, and `/etc/fwupdate/post.d/` not at all;
read on the device, 2026-11-22). The start joins the job the boot
queued and returns once the restore is done, or at once when it is done
already (`RemainAfterExit=yes`). The restore's own 30-minute start
timeout counts only once its job runs, after `unifi-core.service`, and
the chain's own unit, `Type=oneshot`, has no start timeout at all, so the call runs under
`timeout 2400`, the 30 minutes and ten more; a call cut off leaves the
job in place, and the run goes on behind dpkg's lock. The start cannot
wait on the chain itself: nothing the restore is ordered after is
ordered after `udm-boot.service` (`systemctl list-dependencies --after
--all --plain` on the restore names no `udm-boot.service`, where the same
on `multi-user.target` does; read on the device, 2026-11-22). The record
says that the run waited, and for how long. A restore that failed is not
started again, since that would run it a second time, and the run goes
on behind dpkg's lock. The firmware base is read after the wait, so what
the restore installed is in it. **Other boots do not wait**: one that
finds the set installed stops before this, and one without the mark
costs one `systemctl is-active`, the restore being skipped and never
`activating`. An ordering of the whole chain after the restore
would hold every boot instead, since a unit its condition skips still
waits for what it is ordered after, here `unifi-core.service`, which
becomes active later in the boot than the chain does.

**What remains is a defense, and the record that confirms the cause.**
dpkg takes its locks without waiting (`modstatdb_lock`, dpkg's
`lib/dpkg/dbmodify.c`), so a second dpkg refuses rather than running
beside the first, and apt waits for them only when `DPkg::Lock::Timeout`
says so (`debSystem::Lock`, apt's `apt-pkg/deb/debsystem.cc`; it does not
wait by default). Every apt run of the script therefore waits for them,
and before the base is recorded, and before each dpkg the script runs
itself, it reads what holds dpkg's frontend lock off `/proc/locks` and,
while something does, waits for it through `apt-get check` under the
same bound. A process the table names counts only when it has the lock
file open, since the table is searched by the file's number on its
filesystem alone, which another filesystem's file can share. The bound is 300
seconds a wait, a first guess at how long another dpkg holds the lock,
which the record measures. A holder that never lets go costs three
waits in a row, before the base, apt's own inside the install and
before the offline cache, so about a quarter of an hour passes before
the rest of the chain runs. On the boot after a firmware update, the rest
of the chain, `40-machines.sh` included, also waits for
`unifi-core.service` and then for the restore, up to the restore's 30
minutes, with the 40-minute bound behind that. That is the price of
the set on that boot: the machines need it, and a dpkg that runs before
the restore ends is killed. **The base is recorded only when the wait
found the lock free**, so it is copied from a database no other dpkg is
writing. A lock still held when the wait ends is not broken: the base is
not recorded and its release is not written, so the next boot that
finds none of the set installed records it, and apt or dpkg refuses the
install after it, and the run fails.

**A dpkg that ends on a signal under apt is answered by one retry.** apt
reports such a dpkg as `Sub-process /usr/bin/dpkg exited unexpectedly`,
or as `received a segmentation fault` for `SIGSEGV`, both untranslated
(`pkgDPkgPM::Go`, `apt-pkg/deb/dpkgpm.cc`); a dpkg that met a held lock
exits instead, and apt reports `returned an error code`. The killed dpkg
leaves a journal it did not replay, and apt refuses to install over it. On
that report the script waits for the lock, runs `dpkg --configure -a`,
which replays the journal, and installs through apt once more. A second
failure fails the run, and the offline cache is still tried after it,
so the machines can start on a boot the health reading reports as
failed. Any other failure of apt's install, an archive out of reach
first among them, would meet a second install the same way, and goes
straight to the cache.

**Every run that goes past finding the set installed keeps a record in
`/data/custom/dpkg.history`**, one line each, stamped with the UTC time
and the firmware's release. It says what the run found at dpkg's lock
before each step and after `apt-get update` (free, or held by which
process, its command line and its parent's, and for how many seconds),
apt's own `Waiting for cache lock` lines, each retry, and how the run
ended. On each death of a dpkg under apt it also keeps what will not
outlast the boot: the kernel's lines of this boot's out-of-memory kills,
and the restore unit's journal since the run began, which names the
process it killed. The record is on `/data` because the boot it is read for is
the first after a firmware update, whose journal this program does not
rely on keeping. Read after the next such boot, it confirms the cause
above: no death, or a death the restore's journal claims. Only a run
that finds part of the set missing adds to it, a few lines each time.

A failing `10-packages.sh` does not stop the rest of the chain.
`udm-boot.service` runs the files of `/data/on_boot.d` through `xargs -n
1` (`templates/udm-boot.service`), and GNU xargs runs every file
whatever an earlier one exits with, unless one exits 255. It exits 123
at the end, so the unit is marked failed. The script exits 1, never 255,
so `20-units.sh` and every script after it still run on that boot, and
the failure shows on the unit.

The update's first boot saves the new firmware's database, reaching apt
or not, and resolves the cache against it only when it reaches apt.
**A first boot with no network leaves the cache resolved against the
previous firmware until something re-resolves it.** That boot installs
the whole set from the cache, and a boot that finds the set installed
stops before apt, so the cache stays resolved against the previous
firmware until a run reaches apt. That is a boot that finds part of the
set missing (a push that grows the set among them), the next update's
first boot that reaches apt, or `10-packages.sh --refresh`, the one an
operator runs. `--check` is what reports the state (below). A firmware that shipped a
package of the set itself would give no boot that finds none of the set
installed, and the base would stay the older firmware's until one did.

**Two arguments run the script for a person or the homelab host
rather than for the boot.**
`10-packages.sh --check` changes nothing: it calls neither apt nor
dpkg, completes no swap, and removes no download directory. It prints
one line per reason and exits 1, for either of two reasons, and
otherwise prints nothing and exits 0. One is a member of the set with no deb in `dpkg/`, which is
what a set that grew on a boot whose refresh failed leaves. The other
is a recorded base the cache was not resolved against, read by
comparing `dpkg/release` with `dpkg.base/release` byte for byte, so the
clock a boot ran under does not enter the verdict. Comparing the
installed versions with the cached debs instead would pass the state the
paragraph above describes, since that boot installed the cache as it
was. Before any base exists, the superset is the only cache there is,
and a deb of every member passes. Without a base, what the members need
beyond the firmware is not known, so that pass does not say the
superset holds it: a member installed outside this script can lack a
dependency, and the offline boot then fails and says so
([gateway-cutover.md](gateway-cutover.md) §5). Where a swap was cut short, the check
reads the new half, which is the cache the next run of the boot path or
of `--refresh` puts in place.

`10-packages.sh --refresh` runs the refresh a boot runs after apt
installed the set, and is the remedy for a failed check. It needs the
set installed, since installing it is the boot path's, and apt
reachable: it runs `apt-get update` first, because a networkless
post-update boot left the lists empty. A download that is not the whole
cache keeps the old one, as the boot's refresh does. A boot whose
install succeeded still exits 0 then, but `--refresh` exits 1, since
the refresh is all it was run for. Before a base exists, it is the
superset refresh with no install of its own: it downloads the set by
name and carries the old cache over, so a dependency the old cache lacks
is not fetched. Any other argument is refused, so a mistyped mode does
not run the boot path.

The cache is refreshed by moving the old directory aside and the new
one into place — two renames, and a run stopped between them leaves the
new cache beside a missing one, which the next run of the boot path or
of `--refresh` puts in place before reading the cache — so **`dpkg/` is
that script's alone**: a file this program wrote there would be deleted
by the next refresh and reported as drift forever after. The program
declares nothing about `dpkg.base/` either, which the script rewrites on
every post-update boot, nor about `dpkg.history`, which it adds to.

**`20-units.sh` converges the unit sources** into
`/etc/systemd/system`, enables them, and restarts the ones whose file
changed. It never restarts `udm-boot.service`, which is the unit
running it.

**It converges the drop-in directories first**, before the unit files,
so that a unit it then restarts starts with the statements its
drop-ins carry. A drop-in is where a statement lives that belongs to
one unit rather than to the file it is written in — including a unit
this program never writes, as `systemd-nspawn@<machine>.service` is
(§1.1). A drop-in is an amendment and not a declaration, so nothing is
enabled or started from one: the script installs and removes `.conf`
files and reloads systemd, which is what makes a statement apply to
the unit as it stands.

**A script here mirrors deletions only inside a directory that is
wholly this program's; a directory it shares, it only adds to.** That
one rule decides each of them. `/etc/systemd/system` is shared
with the firmware, so a live unit file with no source is left where it
is, and a unit is retired from the other side instead — deleting the
resource that declared it removes the source and, in the same session,
disables the unit and removes the live copy. That delete removes only the
source its resource last wrote: one edited or touched on the device since
is left, with the unit, and the run warns naming it, so the source is then
the operator's to remove (`providers/device_files/provider.py`).
`/etc/systemd/nspawn`
(§1.1) holds nothing that is not this program's, so a settings file
belonging to no declared machine is removed. A `<unit>.d` directory
this program has a source for is its own the same way, so a live
drop-in with no source goes — while a `<unit>.d` it has no source for
belongs to whoever made it and is not entered at all.
`/etc/systemd/network` and `/etc/systemd/networkd.conf.d` are shared
with the firmware, so `05-networkd.sh` only adds to them, and a file is
retired by the delete of its resource, as a unit is.

Mirroring is what makes a removal survive a device this program did
not push it to: a recovery boot after a firmware update runs these
scripts with no apply in flight, and in a shared directory that would
delete the firmware's files.

**The layers above reach the mechanism through it, not around it.** A
component that needs a script in the boot chain, an executable, a unit,
a drop-in on one, a file of `networkd`'s configuration, or a directory
asks the persistence layer for one and
gets back a resource of its own: where the file goes, what mode it takes
and what runs once it lands are the mechanism's decisions, while the
file itself belongs to the component that needs it and goes away when
that component stops declaring it. A directory is asked for the same way
and is a resource of its own: its existence, kind, mode and ownership
are compared against the device, so one removed there is a change the
next preview reports, while nothing about its contents is ever declared
— which is what lets the layer that fills it own everything inside, and
why a directory this program stops declaring is removed only while it is
empty. The one directory no layer asks for is a drop-in's `<unit>.d`:
its name is the amended unit's rather than a layer's choice, and two
components amending one unit would otherwise have to agree on which of
them declares it. The delivery of the first drop-in in it creates it,
the delete of the last removes it, and nothing about it is compared
against the device.

**A declared path holds what the declaration names, or nothing is done
to it.** The three resources — a file, a directory, a root filesystem
tree — answer it the same way: what is at the path is compared, not
merely whether something is there, so anything of another kind is drift
a preview reports, and no operation turns one kind into another. A
**symbolic link** is the case that decides the rest, because every
command is silent about one differently: `mkdir -p` and `chmod` go
through it, `mv -f` lands a file inside a link to a directory and
replaces a link to a file, `rm -f` deletes it, and `rmdir` refuses it
only on the day of the delete. Following it converges a place nothing
declared and replacing it throws away an indirection somebody placed
deliberately, so it is refused instead.

Any other wrong kind is refused too, by whichever end can say so.
Where a command refuses of its own accord the device's own words stand —
`mkdir -p` will not take a path a file occupies, `rmdir` refuses
anything that is not a directory. Where none does, the push asks
first: `mv -f` moves a staged file *inside* a directory and reports
success, `rm -f` deletes a named pipe or a socket without a word, and
a root filesystem's `mv` renames whatever sits at its path aside for
the next push to delete. The one kind a tree displaces is a directory,
which is the tree it was told to replace. What resolves any of it is a
decision on the device: declare what is actually there, or take it
away. It is the last component alone, which is why `/data` being a
symbolic link on this box is not this case — a link higher up a path is
traversal nothing here can see.

**New device automation is a systemd unit plus an executable in
`bin/`**, unless the operation manipulates systemd's own configuration
— installing its packages, its units, its nspawn files, its machines,
`networkd`'s configuration — in which case it is a script in the boot
chain. A unit gets its own
journal, its own failure in `systemctl status`, a restart policy, and
it can be run again outside boot; what it cannot get is a place before
the unit store exists, which is what the scripts above need and
what the numeric order of `on_boot.d` expresses. **An executable that
something runs on demand — a push's hook, an operator, the homelab host
over SSH — is an executable alone**, with no unit: it runs nothing on
its own, so there is nothing for a unit's journal, failure state or
restart policy to hold. `machine-rollback` (§1.1) and `gateway-health`
(§1.6) are of this kind.

**The container services of §1.1 are a layer on top of this one**, and
they reach the device only through it. That layer — the nspawn runtime
— is what a machine runs on: it asks the mechanism for its two
boot-chain scripts, for the `machines/` directory they work in, for the
`machine-rollback` executable a failed push reaches for, for the bridge
watchdog as a unit and an executable pair, and — once per machine, as
that machine is declared — for the drop-in its instance of the template
unit carries. It asks for `networkd`'s two files as well (below), and
every machine's files wait on them, so no port exists before `networkd`
has been told of it. It also states the
packages the machines need, which is how `systemd-container`, the
name-service module that resolves a started machine, and the two
programs the device pulls and unpacks its own root filesystems with
reach `10-packages.sh` without that script naming a package of its own.
The machines themselves are the workloads on it, and they own nothing
of the framework.

**A service the firmware enables stays enabled; this program constrains
it by adding configuration, and gives it none of this program's
links.** `systemd-networkd` is the instance. The firmware enables it,
and under its defaults (`ManageForeignRoutingPolicyRules=`,
`ManageForeignRoutes=` and `ManageForeignNextHops=`, each on) `networkd`
removes every routing policy rule, route and next hop it did not create
whenever it configures a link, rules of protocol `kernel` excepted
(networkd.conf(5)). The firmware's policy routing is made of
such rules, `lookup main` among them, and without them the gateway's
own packets get no route and every VLAN goes silent. `networkd` runs
that removal only from the configuration of a link a `.network` file
matched, so a `networkd` that manages no link removes nothing. The links this program puts within its reach are the
machines' host-side `vb-*` ports, which systemd's own
`80-container-vb.network` matches, and the firmware detaches and
re-attaches them on every controller apply, after which `networkd`
configures each one it manages again. The runtime therefore declares two
files:

-   **`10-kluster-machines.network`**, in `/etc/systemd/network`, which
    matches what the stock file matches (`Kind=veth`, `Name=vb-*`) and
    marks it `Unmanaged=yes`. systemd.network(5) describes `Unmanaged=`
    as the way to keep matching files from interfering with an interface
    another program fully controls, and these ports are such interfaces:
    `systemd-nspawn` brings each up and sets its master, and the bridge
    watchdog restores a master the port lost. The name sorts ahead of
    the stock file, and `.network` files from every directory are sorted
    together, the first match applying. It matches what this program's
    machines create and nothing else, so no `.network` the firmware ships
    is overridden. This file takes away the event that removes the rules.
-   **`10-kluster.conf`**, in `/etc/systemd/networkd.conf.d`, which
    turns those three options off, so a link `networkd` comes to manage
    for any other reason still costs the firmware nothing: with them
    off, `networkd` does not enumerate foreign objects at all. A systemd
    older than 256 logs `ManageForeignNextHops=` as unknown and ignores
    it. **This drop-in is a workaround of the firmware's, cut as a
    separable layer**: its boundary is one declaration in the runtime
    (`nspawn.FOREIGN_MANAGEMENT`, rendered into the file and into the
    reading) and one file on the device; it goes when the firmware sets
    these itself or stops running `networkd`, by deleting that
    declaration, and the `.network`, the delivery and the other readings
    stay; the reading of §1.6 that holds every option to its declared
    value, and the boot-chain case in `tests/test_nspawn_runtime.py`
    that runs the chain on a device whose `/etc` was wiped, are its
    tripwires.

The drop-in lands before the `.network` on a push, so the restart the
`.network` file's delivery causes is already under foreign management
off. **No mask, and no restorer.** Masking `systemd-networkd` would take
away a service the firmware chose to enable, which is a change to the
firmware beyond what the design needs, and a reading that finds no
consumer on one release cannot say what a later one intends. A
device-side unit that put the rules back would make this program a
second owner of the firmware's rule set, and nothing on the device
watches it (§1.6).

**One package in the set is for a consumer off the device**: `rsync`,
which the homelab host's backup pull runs on this end of its session to
copy the controller's autobackups off the box. Nothing on the device
uses it, so no layer requires it; the gateway states it itself
(`components.gateway.BACKUP_PULL_PACKAGES`). Without it in the set, the
first firmware update takes `rsync` with the rest of `/usr`, and the
pull fails from then on at that transfer — the one the "UDM replaced"
playbook of §3 restores from.

### 1.3 The routing session: one manager, and it is the controller

The BGP session the `lan` pool arrives over
(cluster/architecture.md §3.4) is held by the firmware's routing suite,
FRR, which the firmware runs as the controller's own children whenever
the site holds a BGP configuration and runs not at all while it holds
none. This program declares that configuration.

**The BGP session has one manager, and it is the controller.** This
program declares the site's BGP configuration as a controller object;
it puts nothing under `/etc/frr`, starts no routing daemon and delivers
no unit for one. A configuration edited on the console's BGP page is
drift, which the next preview reports and the next apply writes back.
The reason is one no firmware changes: there is one `bgpd`, one TCP 179
and one kernel routing table, and whichever manager starts second fails
and stays failed. With the controller as the only one, nothing can
start a second.

**The configuration is one object on the controller**, the site's
singleton on the Network v2 API, `v2/api/site/<site>/bgp/config`, which
the console's Settings → Routing → BGP page uploads to. Its text is
FRR's own configuration language, rendered from the session's
declaration (`components/gateway/routing.py`): the worker VM as the
BGP peer, with the inbound prefix-list and the prefix cap that keep a
compromised (or impersonated) peer from advertising the LAN out from
under itself (declarative/cluster-infra.md §2), and on the IPv6 family
an inbound route-map that sets the next hop of the routes the worker
sends (below). It carries the session's authentication password, so it
is a secret in state and in every preview. The password therefore rests
in the controller's site configuration, and so in its autobackups and
in their weekly copy on the homelab host (§1.6). The session's confinement is the prefix-lists and the
cap.

The object is declared through `kluster.providers.unifi_bgp`, a dynamic
resource of this repository's own, because the pinned `filipowm/unifi`
provider has no BGP resource. Its identity is the site; it declares
the text, the description and the file name the console shows beside
it, and no switch, since a declared configuration is a switched-on
one. Its `create` reads first: it refuses, by name, a configuration
that differs from the declared one, which is deleted in the console
rather than adopted, and takes an identical one as created, which is
why every replacement is delete-first; every write is read
back; its `diff` reads the controller, so a console
edit or the page switched off is in a preview without a refresh. A
replacement therefore leaves the session down from the delete to the
create; a rename of the resource carries an alias, since
without one the create under the new name and the delete under the old
are a replacement the option does not order. The package's docstring is the
contract, and states what removes it; declarative/physical.md §6 holds
the tripwire.

**The IPv6 routes go through the worker's link-local.** The one session
runs over IPv4 and carries both families, so the worker sends its IPv6
routes with its IPv4 address as an IPv4-mapped next hop, and the kernel
refuses a route through that. The route-map on the IPv6 family sets the
worker's link-local instead (`set ipv6 next-hop local`); the daemon
installs each route through it on the interface the session runs over,
the cluster VLAN's bridge, and the kernel needs nothing more of a
link-local gateway than that interface. Whether the routes are valid
still follows the session's IPv4 address, so a wrong link-local installs
routes that reach nothing, with the session up and nothing reporting it.
That is why the address is a constant derived from another one
(`conventions.HOMELAB_NODE_LINK_LOCAL`, the EUI-64 of
`HOMELAB_NODE_MAC`) and why the reading that proves it is the neighbor
table rather than the route (gateway-cutover.md §5). The route-map, the
line that applies it and the declared link-local go together: a peer
that sent a usable next hop of its own would take all three away, and
nothing else would change shape. The rule it follows is general: **a
guest whose link-layer-derived address a declaration depends on declares
its MAC, and a next hop on a shared link is the neighbor's link-local,
derived from that MAC** (homelab-host.md §2).

**How the firmware runs it** — read on the device 2026-11-14, on UniFi
OS 6.0.17 with Network 10.6.109, except where a statement names
2026-12-24, which is UniFi OS 6.0.19 with Network 11.1.61. The image's
suite is `frr 10.1.2-1+ui-1-35995+g695732fae09e` in both. Each is a
statement about its releases, and is owed again when the first number of
either moves, or the device's base does:
[operations.md](../operations.md) §2.10, step 12, says how each is read.
What a delete and an upload of the configuration do is not read there
and keeps its date. The reading takes the home's routes to the `lan`
pool away until the next configuration's session is up, for which no
document has a time. Only a replacement of the configuration rests on
either, and it shows a change by itself: the provider reads both writes
back, and `gateway-health` reports a daemon that does not hold the
declared peer.

-   **The image ships the suite and no unit for it.** `bgpd`, `zebra`,
    `watchfrr` and `mgmtd` are in `/usr/sbin` and `vtysh` in
    `/usr/bin`; there is no `frr*` unit in the image's read-only lower
    layer (`/mnt/.rofs`), and no unit on the device names `frr`,
    `zebra` or `bgpd` (read 2026-12-24).
-   **The controller is the suite's parent.** With a configuration on
    the site, `ubios-udapi-server` runs `zebra`, `mgmtd` and `bgpd`,
    each in a control group of its own, and no `watchfrr` (read
    2026-12-24). With none, nothing of the suite runs and nothing
    listens on 179. Deleting the object stops the suite within seconds
    and leaves no route behind.
-   **The controller writes nothing under `/etc/frr`.** The image's own
    files there — `daemons`, `frr.conf`,
    `support_bundle_commands.conf` and `vtysh.conf`, whose originals
    are under `/mnt/.rofs/etc/frr/` — keep their content and their
    times through an upload and a delete. With the configuration held
    they are the directory's only files, each as its original is (read
    2026-12-24).
-   **The text reaches the daemon whole.** The API key reads
    `frr_bgpd_config` back whole, and `vtysh -c 'show
    running-config'` holds both address families, both prefix-lists,
    the cap in each family, and the IPv6 route-map with the line that
    applies it. Both were read on 2026-12-24.
-   **A controller change that is not about BGP leaves the session
    alone.** A provisioning pass forced on the gateway leaves `bgpd`
    on the same process. What an update of the configuration itself
    does to a running session is not read.
-   **The startup sweep removes nothing.** The kernel-facing daemon
    deletes, at start, routes carrying the protocol ids it considers its
    own: {11, 42, 186–198}. The routes of the `lan` pool are the suite's
    own and carry 186, `bgp`. Every other route of the device carries an
    id from {2, 3, 4, 9, 16, 200} — kernel, boot, static, router
    advertisement, DHCP, and the controller's own policy id
    (`rt_protos.d/ubios-udapi-server.conf`). They were read on
    2026-12-24, but for 3, read on 2026-11-14: `ip route` prints that one
    only with `-d`. So the two sets are
    disjoint, and FRR's own `pbr` id, 195, is not in use. The decision
    is by number, so a name the controller's vocabulary and FRR's share
    is cosmetic.
-   **The two youngest lines of the declared text date from 2018 and
    2020**, and they are the ones a firmware jump puts at risk first:
    `frr defaults traditional`, the configuration-profile mechanism
    upstream took in October 2018, and `no bgp ebgp-requires-policy`,
    the knob added in February 2019 and needed here since FRR 7.4 in
    July 2020 made an inbound and an outbound policy a precondition for
    an external session to install anything. The rest is Quagga-era
    syntax, and nothing in the text is deprecated in 10.1.

**The configuration is read by what the daemon answers** (§1.6): the
health reading asks `vtysh` for the declared peer, and a firmware that
moved the suite again is what that reading notices first.

### 1.4 Authorized keys

The device has one account, `root`, and it is reached by public key. The
keys this program declares are one file each under
`/data/custom/authorized_keys.d/`, and **`authorized-keys.sh`** — an
executable in `bin/` run by **`authorized-keys.service`**, a
`Type=oneshot` unit (§1.2) — appends any that
`/root/.ssh/authorized_keys` does not already hold, then leaves the
directory and the file with the modes the ssh daemon insists on. It ends
the file's last line first where nothing else did: appending onto a line
that never ended would run a hand-added key together with a declared
one, and authorize neither. It is also each key file's post-apply hook,
so a key declared during a push is usable when that push returns rather
than at the next boot. A key is a file of its own so that adding one
edits nothing: two keys are independent, one moving while the other does
not, and `authorized-keys.sh` is a loop over a directory rather than the
renderer of a file it would then own.

**Append-only, and that is the design.** The file also holds keys
nobody declared: an operator's own, one pasted in during a recovery
where this program was not reachable. Mirroring the declaration onto it
would delete those, which on this machine means locking out the person
holding the only other way in. A key is added when it is absent and
nothing is ever removed, so retiring one is an act on the device rather
than a delete of a resource here.

`/root` is off `/data` and stands where `/etc` does (§1.2): carried
across every firmware update observed so far, and not promised across
any. So day to day this converges nothing; it is load-bearing after a
major-version jump or a factory reset, on the same reasoning as
`20-units.sh`.

What the `physical` stack declares is one key: the public half of the
credential its own sessions present, which is a constant in
`conventions` for the reasons the device's host-key pin is one — a
public key is not a secret, and a constant is what a preview shows a
reviewer (credentials.md §3).

### 1.5 The legacy vhosts, and how they leave

**No legacy vhost is left.** Every name the proxy answers for is one of §1,
its one wildcard certificate is the primary zone's, and no application is
behind it. What it serves beside those names is the list of §1.7, at its
own address. The legacy census, `conventions.gateway.LEGACY_VHOSTS`, is
empty.

A row of the census is one name under the retiring `lan.ucw.phd` zone and
where the proxy sends it. A row brings the zone back whole: a second site
block, the second wildcard certificate that block is served on, the
certificate's line in `gateway-health --certificates` (§1.6), and the
resolvers' rules for the name (declarative/dns.md §4.3). An empty census
renders none of them. The census stays, with what renders from it, because
the revert of Wave D's cut is a step of that wave's way back, and both go
at the wave's retirement (cluster/migration.md §2).

**The token on the device reaches one zone more than is declared for it,
until it is minted again.** The retiring zone is a name inside `ucw.phd`
rather than a zone of its own, so the challenge for its certificate is
written there, and the token was minted for `ucw.phd` as well as for the
primary zone. The zones a mint asks for are
`credentials.derived.GATEWAY_ACME_ZONES`, held equal by a test to the
zones the vhosts are in, which is the primary alone. **The token is minted
again at the end of Wave D's soak, and not before**: until then, a revert
of the cut serves its block on the certificate the proxy still keeps in
its state directory, and the token can still renew it. A token that has to
be minted sooner (§3) reaches the primary zone alone: a revert then still
serves the block on the kept certificate, and the token is minted again
from the reverted tree before that certificate is due for renewal. **Nothing
else takes the bare label `bt` before the soak ends either**, neither a
route nor a declared host or its alias: the resolvers' list refuses a name
that two blocks answer (declarative/dns.md §3), so the revert would be
refused.

### 1.6 Reading the device from the homelab host

Nothing on the device watches it. It runs no timer and no daemon for
the purpose: the homelab host reads it from outside, which is also what
notices a device that does not answer, and the device holds no
credential to deliver an alert with. Three pieces do the reading, and
each sits where the fact it compares against is declared:

| Piece | Lives in | Runs | Compares the device against |
| --- | --- | --- | --- |
| `gateway-health` | this repository, rendered onto the device as `/data/custom/bin/gateway-health` | on demand, over the homelab host's SSH | what `Gateway` declares: its machines and the bridge each attaches to, the units the persistence layer delivers, the BGP daemon's hold on the declared peer, the PD lease's shape, delegated prefix length and live bridge match for each network of reading 9, the networks the controller's UPnP answers, the public records the gateway keeps, the list of Sony's names the proxy serves, the offline package cache, the base the program is written for, what `networkd` is told, and the settings the console updates UniFi OS by; the kernel's record of the WAN port's carrier since before the last daily run; and the release of UniFi OS the console is offered |
| `check-gateway` | homelab-ops, behind a yadm timer on the homelab host | daily | `gateway-health`'s verdict, the proxy's certificates as a LAN host sees them, and how fresh the copies of the backups are; it mails each finding with its playbook, and checks in to a Home Assistant timer of its own after every run that delivered its findings or had none |
| `gateway-backup-pull` | homelab-ops, behind a yadm timer on the homelab host | weekly | nothing: it copies the controller's autobackups into `~/.config/gw-backups` |

The two host jobs are scripts in homelab-ops, a repository of the
homelab host's own, run by timers yadm installs there and pinned by
yadm's mise configuration. No stack owns the host's own units
([sources-of-truth.md](../sources-of-truth.md) §2), so this repository
holds neither of them; what it holds is the contract they read, which
is `gateway-health` and its playbooks in §3. How the cutover window
starts and stops each of them is
[gateway-cutover.md](gateway-cutover.md) §3–6.

**`gateway-health` reads the device against the declaration, its
record of its recent past and the release it is offered, and writes
nothing.** It is rendered from the
same declarations `Gateway` builds its children from, so a fifth
machine or another delivered unit is read from the push that declares
it, and it is an executable with no unit (§1.2). On a healthy device it
prints nothing and exits 0. Otherwise, it prints one line per finding
and exits 1:

    <subject>: <state> — playbook: physical/gateway.md §3, "<title>"

The title is a bullet of §3, spelled as it is there. Where
something ends the readings ahead of the last one, the program prints
what they had found, and exits with the status of what ended them, such
as 2 for an error of the shell. A program that is itself killed prints
nothing. So silence is a healthy device
only beside exit 0, and the findings are all there are only beside
exit 1.

**A daemon the firmware starts on the controller's behalf is read by
what it answers, never by a unit's state.** No unit of the device's
says anything about such a daemon: the routing suite has none, and the
controller is its parent (§1.3). So the reading asks the daemon itself,
and a unit's state is read only for a unit this program delivers.

What it reads:

1.  **Every declared machine runs**: `systemd-nspawn@<name>.service`
    is active for caddy, both resolvers and the overlay member. The list
    is the declaration's, not the device's `/etc/systemd/nspawn`: a
    firmware update that does not carry `/etc` across removes exactly
    those settings files (§3), and a list read off them would be empty
    in the case the reading exists for.
2.  **Every unit the persistence layer delivers is enabled and
    active**: `udm-boot.service`, the bridge watchdog,
    `authorized-keys.service` and `kluster-ddns.service`. Each
    `Type=oneshot` unit among them sets `RemainAfterExit`, so a run that succeeded leaves it
    active and one that failed leaves it failed. `udm-boot.service` not
    active is the boot chain's last run having failed: a failing
    on_boot script marks it failed, the package step among them, which
    fails whenever the run ends without the set installed, and whenever
    apt's install is itself the finding: a second failure after the
    replay, or an exit 0 over a member it did not install (§1.2). That finding names a
    playbook of its own.
3.  **The BGP daemon holds the declared peer**:
    `vtysh -c 'show bgp neighbors <peer> json'` answers, and names the
    session's neighbor at the cluster's AS (`conventions.CLUSTER_ASN`)
    as its remote AS. A `vtysh` missing from the device, a suite that
    does not answer (`Exiting: failed to connect to any daemons.`,
    which is the answer while the site holds no configuration), a peer
    the daemon does not hold, a peer whose answer names no remote AS,
    and a peer at another AS are each one finding. This is what proves the configuration *accepted*, which
    nothing before it in the chain does: the controller takes the text
    and answers success, and only the daemon says whether it holds the
    session. The session's state is not read: it stays down, `Idle`
    on the recorded answer, until the worker peers.
4.  **The overlay member is online**: `zerotier-cli info` reports
    `ONLINE`, or `TUNNELED` for a member that reaches its roots only
    over ZeroTier's TCP relay, which is reachable all the same. Either
    holds from the member's first start, before the roster authorizes
    it as well as after. The client runs in the mount namespace of the
    machine's leader, which holds the daemon's state and token:

        leader=$(machinectl show --property=Leader --value zerotier)
        nsenter --target "$leader" --mount -- /usr/sbin/zerotier-cli info

    `machinectl shell` cannot run it. machined starts a shell's command
    through the guest's own systemd over the guest's system bus, and
    these machines run s6-overlay with neither (§1). The member
    shares the host's network, so the client reaches the daemon's local
    port without entering anything else. The member is read only while
    its machine runs, so a machine that is down is one finding rather
    than two.
5.  **The offline cache would carry an offline boot**:
    `10-packages.sh --check` passes (§1.2), and the reasons it prints
    otherwise become the finding. The rule for a cache that would carry
    an offline boot is the mechanism's alone, so this reading does not
    restate it.
6.  **The base is the declared one** (§1): the major release
    `/etc/debian_version` starts with is `DEVICE_BASE`'s Debian
    release, `dpkg-query -W -f '${Version}' dash` gives its `dash`
    version, `readlink -f /bin/sh` is its shell, the release
    `systemctl --version` names is on its side of 258, and
    `python3 --version` reports Python 3.12 or later (required by
    `kluster-ddns`). Each mismatch is
    one finding, as is a `systemctl` whose answer names no release, a
    `dpkg-query` that gives no version, or a missing `python3`. The firmware's own release
    is not compared, nor a point release: one that keeps the base moves
    nothing these facts decide, and a finding on every vendor update
    would be noise. The `dash` version is compared whole, Debian
    revision included, since a revision within the release can add a
    patch that changes what a script may say, and the suite runs the
    device's scripts under the package's own build.
7.  **`networkd` can remove none of the firmware's policy rules** (§1.2),
    read three ways, each finding naming one playbook:
    -   *the consequence*: in each family of `POLICY_RULE_FAMILIES`,
        IPv4 and IPv6, `ip -<family> rule show` holds a rule that looks
        up `main`, and a family without one is a finding naming
        `ip -<family> rule`. With that rule gone the gateway cannot
        route its own replies, so neither the SSH run nor its mail can
        be counted on while it is gone; this reading is for an operator
        at the device's shell after a controller apply, which the
        playbook prescribes. The healthy device holds the firmware's
        `32000: from all lookup main` in both families, and neither
        holds the kernel's default `32766: from all lookup main`, which,
        being of protocol `kernel`, would survive `networkd` and keep
        the reading from firing. At 32766 the IPv6 set holds the
        firmware's `lookup 201.eth8` (read 2026-11-15);
    -   *the trigger*: `networkctl list` shows no link whose setup state
        is other than `unmanaged`. A finding names each managed link.
        It is skipped while `networkd` is not active, since a stopped
        daemon manages no link;
    -   *the guard*: every option the declared drop-in sets reads as
        declared in `systemd-analyze cat-config systemd/networkd.conf`,
        the main file and the drop-ins in the order `networkd` applies
        them. Within `[Network]` the last assignment that parses wins,
        every spelling of yes and no that systemd accepts read as the one
        it means; an assignment that does not parse, an empty one
        included, is ignored, and the earlier value stands, as
        `networkd`'s own parser does. So a later-sorted file that turns
        an option back on is a finding naming the option, and an option
        no assignment sets is one too, being at its default. The options are rendered from
        the declaration that renders the drop-in, so the file and the
        reading cannot part. This is the configuration on disk: nothing
        reports what the running daemon loaded, which is why
        `05-networkd.sh` restarts `networkd` on every change.

    The trigger and the guard report the armed state, before any harm,
    and those are what the daily run is for. From outside the site, an
    unreachable gateway fails `plan-physical` on merges affecting
    `physical` and at the weekly drift run (§3).
8.  **Every machine on a bridge is attached to it**: the host end of the
    pair nspawn made for the machine, its port, has the bridge the
    machine's settings name as its master. The list is the
    declaration's machines that name a bridge, today caddy and the
    resolvers; the overlay member shares the host's network and has no
    port. A port without that master is the state §1 says systemd has no
    view of, the machine and the bridge's device unit both active while
    the container talks to nothing. The bridge watchdog restores such a
    port, so a finding that a second run repeats is one it did not
    restore; the two readings that do not repeat are in the playbook.
    The port is found from
    the machine's own end of the pair, `host0`, whose peer index
    `ip -o link show` prints in the network namespace of the machine's
    leader, and that index is then looked up among the device's links:

        leader=$(machinectl show --property=Leader --value <name>)
        nsenter --target "$leader" --net -- ip -o link show host0

    It is not found by name. nspawn names the port `vb-` and the
    machine's name, and where that is longer than the 15 characters an
    interface name holds, it keeps the front and puts a hash of the
    whole name at the end (systemd.net-naming-scheme(7), `v245`):
    `vb-adguard-alice` is one such name. The finding quotes the name the
    device gives the port. A machine that is not running is reading 1's
    finding, and its port is not read.
9.  **The PD lease and every declared network's bridge agree**, read
    for each network on the site's delegated prefix that this program
    declares or names a host's global address on (`NETWORK_BRIDGES`;
    the cluster network, on `br7`, and the server LAN, on `br0`).
    No delegated prefix or /64 value is rendered into the executable;
    a routine ISP prefix rotation leaves the reading silent and
    changes no file on the device:
    -   *the lease*: `/data/udapi-config/pd.leases` exists and holds
        one line for the bridge on `eth8`, with six fields — a valid
        IPv6 network no longer than `/64` with zero host bits in the
        third field, a valid IPv6 `/64` network address inside that
        prefix with zero host bits in the fourth, and integer lifetimes
        in the fifth and sixth, which is the shape the `physical` run's
        read of the lease knows. A missing file, a missing or duplicate
        line, or a line of another shape is the finding "The PD lease no
        longer reads as declared", quoting the offending line or lines.
    -   *the delegated prefix length*: the third field's prefix length
        equals `conventions.DELEGATED_PREFIX_LEN` (`/60`), regardless
        of which prefix value the ISP delegated. Another length is the
        finding "The site's delegated prefix length changed", quoting
        the delegated prefix from the lease and the declared length.
    -   *the bridge*: `ip -6 -o addr show dev <bridge> scope global`
        holds the gateway's first address (`::1/64`) on the `/64`
        named in the lease's fourth field, compared canonically. A
        bridge holding both an old deprecated `/64` and the new `/64`
        during rotation overlap passes; a missing bridge or one
        lacking that gateway address is the finding "The PD lease no
        longer reads as declared", quoting what the bridge holds (or
        what `ip` printed). This reading belongs to the lease read's
        layer (§4.2) and leaves with it.
10. **UPnP answers the networks §4.2 rule 8 names, and no other**: the
    controller's database, read with the device's own client, lists the
    network objects that opt in to the controller's UPnP and NAT-PMP
    service, in a session the server holds read-only:

        runuser -u postgres -- psql -XAt \
          'port=5434 dbname=unifi-network options=-cdefault_transaction_read_only=on' \
          -c "select concat(ip_subnet, E'\t', name) from config.network_conf where (dynamic_part->>'upnp_lan_enabled')::boolean order by name"

    The database is the Network application's, `unifi-network`, on the
    device's PostgreSQL cluster at port 5434, which admits the `postgres`
    account over its socket without a password. The query is an argument
    because `psql` exits 0 when one given on standard input fails.
    Each network is compared by its subnet, taken to its network address
    (the controller spells it as the gateway's address and the prefix),
    against the subnets of the networks the census's port-mapping row
    names, today the server LAN's. A named network that does not opt in,
    and a network that opts in and is not named, are each one finding,
    "UPnP answers other networks than rule 8 names", naming the subnet.
    The client's standard output alone is parsed. A client that exits
    other than 0 is one more finding, quoting its standard error and its
    exit status. The server LAN's opt-in is set in the console, and this
    reading is what holds it to the census: it belongs to the layer
    §4.2 rule 8 removes once the census declares that opt-in, and leaves
    with it.
11. **The WAN port held its carrier since before the last daily run**:
    the kernel's log, `/var/log/kern.log` (`KERNEL_LOG`), holds no
    `link down` for the WAN port (`WAN_INTERFACE`, `eth8`) timed in the
    window before the reading (`CARRIER_WINDOW`). The kernel logs
    one such line each time the port loses carrier, the driver's name
    ahead of the port's, and a `link up` when the carrier comes back:

        2026-12-03T12:44:55-08:00 DMSE kernel: r8125: eth8: link down

    Each line starts with its time in RFC 3339, at the device's offset,
    which `date` reads. Every loss in the window is one finding together,
    "The WAN port lost carrier", giving the window's length and each
    loss's time in UTC once, in order of time. Nothing places a loss whose
    time `date` cannot read in the window or outside it, so the finding
    counts every such loss, with what `date` said of the first.
    -   **The window** is wider than the time between two daily runs, so
        a loss lies in at least one run's window. The most time between
        two starts of the timer below is `CHECK_SPACING`: the 25 hours of
        the day the clocks go back, `RandomizedDelaySec`, and the minute
        of systemd's default `AccuracySec`. `CARRIER_WINDOW` is twice
        that, taken up to the whole hour, so one run that never happened,
        or that read a loss and could not mail it, leaves nothing unread
        either. The device keeps no record of the last run: a run made by
        hand would move it, and so would one whose mail failed. The price
        is that a loss is in the findings of two or three runs, each
        giving the same time. A change of the timer's schedule in
        homelab-ops moves `CHECK_SPACING`, and the window with it.
    -   **A longer gap** is a host that was off, or runs that failed two
        days in a row. The first run after it reads the window before
        itself, and the rest of the gap is read by hand: "The check
        stopped checking in" in §3 has the command.
    -   **The rotation** is read with it: every file beside the log that
        carries its name and a rotation's number or date, such as
        `kern.log.1` or `kern.log.2.zst`, is read when it was last written
        inside the window. The device's rotation compresses with `zstd`,
        and `zstd -cdf` reads a file that is not compressed as well.
    -   **What the reading could not read** is a finding of its own under
        the same title, beside the finding of any loss it did read: the
        log missing; a file of it that `zstd -cdf` failed on, with its
        exit status and what it said; a file that is not empty and starts
        with no time `date` can read, since `zstd -cdf` copies a form it
        does not know as it is and exits 0; and a log that starts later
        than `CHECK_SPACING` ago, or that gives no time in any file, as
        when every one is empty. A log that starts that late leaves time
        after the run before this one that no run read. One that reaches
        past that run and not through the whole window is no finding: the
        run before read what it lacks. Where that run was lost, the
        check-in's timer has expired, whose playbook reads the gap by
        hand. Where the log starts is the earliest first line of its
        files, those older than the window included.
12. **The console is offered no release of UniFi OS, or one the
    declaration defers.** The console checks for a release by itself
    and keeps what it was told in
    `/data/unifi-core/config/firmware.yaml` (`FIRMWARE_RECORD`), which
    root reads. Three keys of it are the offer: `latest.version`, the
    release as the vendor names it, such as `v6.0.19+7ffc2e2`;
    `latest.tags.ubnt_version`, the same release as `/usr/lib/version`
    spells the installed one, such as
    `UDMPROSE.al324.v6.0.19.7ffc2e2.261119.2229`; and
    `latest.cachedAt`, when the console fetched the record, in
    milliseconds since the epoch. Where the second key is what
    `/usr/lib/version` holds, nothing is offered. Any other string is
    an offer, and is the finding "A release offered to the gateway",
    quoting the first key and the installed release, unless `DEFERRED`
    in `kluster.components.gateway` holds the release, compared whole.
    -   **An old record says nothing about what is offered.** The
        console fetches it about once a day, and one that stops
        fetching leaves it as it was, reading as nothing offered. So
        the reading holds `latest.cachedAt` to `OFFER_AGE`, 72 hours,
        which is three fetches missed, and to no more than an hour
        ahead of the device's clock.
    -   **What it cannot read is a finding**, "The console's offer
        unreadable", and never nothing offered: a file that is missing,
        one that holds none of the keys the two readings of it take,
        any of the three keys missing, null or in another form, a
        `latest.cachedAt` outside those bounds or that is no number,
        and an empty `/usr/lib/version`. A key left empty is null, as
        YAML reads it.
    -   **The file holds a token too**, at the key `token`, so the
        reading takes the keys it names and nothing else of the file: a
        finding quotes the value of a named key where that value is one
        plain word, and names a line it cannot place by its number.
    -   **The file is YAML, read by its shape.** No reading of the
        device's records a YAML parser on it, so the device's `awk`
        reads the one shape this file has, block mappings with one key
        to a line, by the columns its mappings stand at: the same keys
        stand at `latestByChannel.release` a level deeper, and long
        strings are folded over several lines. A named key whose value
        is quoted, folded, a list or a mapping is in another form. A
        line that is no key of the mapping it stands in, and a named
        key given twice, refuse the whole file.

    **The Network application's offer is not read.** The file covers
    UniFi OS alone. The console logs each notice it makes of a release
    of the application, which says what was offered once and not what is
    offered now. So its release is seen on the console's Updates page
    ([operations.md](../operations.md) §2.10).
13. **The console's update settings are the declared ones**, by three
    keys of the same file: `releaseChannel` is `release`, the channel
    the console calls Official, `autoUpdate.schedule` is `null`, so no
    update of UniFi OS is scheduled, and
    `autoUpdate.includeApplications` is `false`, so an update of UniFi
    OS updates no application with it (`UPDATE_SETTINGS`). A key that
    reads otherwise or is missing is one finding, "The console's update
    settings moved". A file that is missing, whose shape the reading
    refuses, or that holds none of the keys the two readings take, is
    reading 12's finding alone, and both readings are then unmade. The automatic updates of the Network
    application are not among these settings, and nothing here reads
    them.
14. **Each public name maintained by `kluster-ddns` has `A` and `AAAA`
    records matching live kernel addresses** (`uplink_targets()`: every
    host in `conventions.hosts.ddns_entries()`, today
    `homelab.h.ucw.phd` and `worker.wan.ucw.phd`):

        dig +noall +comments +answer +time=3 +tries=2 @1.1.1.1 <name> A
        dig +noall +comments +answer +time=3 +tries=2 @1.1.1.1 <name> AAAA

    For `A`, the public resolver answers with one address matching
    `ip -4 -o addr show dev eth8 scope global`. For `AAAA`, it answers
    with one address matching the canonical IPv6 address formed from the
    target bridge's non-deprecated, non-tentative, non-`dadfailed` global
    `/64` (highest `preferred_lft`, outside `fc00::/7` and `fe80::/10`)
    and the modified EUI-64 interface identifier of the target's MAC; if
    the bridge holds no global `/64`, an absent `AAAA` passes while a
    still-published `AAAA` is reported. `kluster-ddns` caches its last
    confirmed writes, so steady state makes no Cloudflare API calls
    (§4.2 rule 9); an out-of-band Cloudflare edit, a deleted record, or
    an expired token surfaces here. Both questions go to a public
    resolver (`PUBLIC_RESOLVER`), whose answer is what a client away
    from home gets. Another address, more than one, none where one is
    expected, or a resolver failure (`dig` non-zero or a status other
    than `NOERROR` and `NXDOMAIN`) produces one combined finding per
    name, "A public name of the home off the WAN address". A run within
    seconds of a new lease or prefix change can read the record before
    the daemon's debounce or the resolver's cache TTL has elapsed, and
    reports it.

15. **The proxy serves the list of Sony's names** (§1.7): asked from
    the device, at `conventions.gateway.SONY_LIST_URL`, it answers with a
    list and not with an error:

        curl -sS --fail --noproxy '*' --max-time 30 --retry 2 --retry-delay 10 -o /dev/null http://10.0.5.180/sony.txt

    The proxy fetches the list from its source on each request, so this
    reads the whole way to it: the uplink, the source, and that what the
    source sent is a list. An error is one finding, "Sony's names not
    served", quoting what `curl` said. A resolver that is answered an
    error keeps the list it has, and AdGuard Home moves a list's "last
    updated" time even when the download failed, so nothing else says
    that the list is no longer fetched. The proxy is asked only while its
    machine runs, so a machine that is down is reading 1's finding alone.

    Two things it does not see. **The age of the list is read by
    nothing**: a source that somebody archived answers as before, for
    good. And **what a resolver holds is not read**, so one that cannot
    reach the proxy keeps an old list unseen.

`gateway-health --state` makes every reading but those of what the
device recorded of its past, today reading 11, of what the console is
offered, reading 12, and of the list of Sony's names, reading 15. It
holds the device to its declaration alone, and none of the three departs
from that: an event the device recorded, an offer, and a source that is
away. Its reading 13 still needs
the console's file, so a file that is missing, of another shape or with
none of the keys is a finding there too. It is the form a reading of the device's state
takes, such as the rebuild drill's ([operations.md](../operations.md)).
The bare form is the daily run's.

`gateway-health --certificates` reads nothing, and prints one line per
certificate the declared proxy obtains: the proxy's address and one
name that certificate covers. Each HTTPS site block of the `Caddyfile`
is one wildcard certificate, so the lines are the controller's vhost
and, while the legacy census has a row, its first name (§1.5). A probe goes to the
address with the name as its SNI, because a site block refuses a name it
does not serve.

**`check-gateway`** runs daily at 08:23, with `RandomizedDelaySec=600`
and `Persistent=true`. Each run:

1.  runs `ssh -o BatchMode=yes -o ConnectTimeout=10 gw
    /data/custom/bin/gateway-health` and relays its lines. A connection
    that fails, an executable that is missing, or an exit that is not 0
    with no output is one finding of the job's own: the check did not
    run;
2.  probes each certificate `--certificates` names from the LAN,
    `openssl s_client -connect <address>:443 -servername <name>
    -verify_hostname <name> -verify_return_error`. The certificate must
    be served, verify for the name and have 21 days or more left. There
    is one probe per certificate because a renewal fails per zone;
3.  checks the backups: `gateway-backup.service` is not failed; the
    newest autobackup on the device that is older than eight days, a
    pull period and a day, is under `~/.config/gw-backups/unifi/`; and
    the newest autobackup on the device is no older than 32 days, which
    is the controller's monthly schedule, a console setting. A pull that
    stopped is otherwise indistinguishable from one that works;
4.  mails the findings, one block each with its playbook, under the
    subject `[actionable] homelab-ops/check-gateway: <n> finding(s)`.
    The bracket is the script's word for the `routine` tier, and the
    rest are the fields of the one channel's payload convention
    ([architecture.md](../cluster/architecture.md) §4.3), so moving the
    job onto that channel changes only the transport;
5.  checks in: the unit's `ExecStartPost=` runs homelab-ops's
    `check-in check-gateway`, which POSTs once, with an empty body, to the
    Home Assistant webhook whose URL is in
    `~/.config/check-in/check-gateway.url`, a file yadm encrypts. The
    webhook restarts `timer.homelab_ops_check_gateway`, 36 hours, whose
    expiry pushes "no check-in from homelab-ops/check-gateway" with the
    playbook "The check stopped checking in" in §3
    ([operations.md](../operations.md) §4, "The homelab host's
    check-in"). systemd runs `ExecStartPost=` only once the run has
    exited 0, which `check-gateway` does when it is healthy and when its
    mail was sent. So a run whose mail failed, one that hangs and one
    that never starts do not check in, and a check-in that fails marks
    the unit failed and names its cause in the journal.

A healthy run writes two journal lines: the run's own, and the
check-in's `checked in: check-gateway`.

**`gateway-backup-pull`** runs weekly, on Monday at 07:41, and copies
the controller's autobackups: `rsync -rt
gw:/data/unifi/data/backup/autobackup/ ~/.config/gw-backups/unifi/`.
The path is the controller's own, and `rsync` on the device end is why
the package set carries it (§1.2). A transfer that fails is named on
stderr and in the exit status. The resolvers' configuration is not
copied: the `dns` stack declares it whole
([sources-of-truth.md](../sources-of-truth.md) R2), and a reset
resolver is set up again from that declaration.

There is no machine manifest: the declaration holds the pins and the
machine set.

**What the readings do not do.** Drift is a preview's to find, not
theirs. No resolver is probed, because every device in the house
notices a resolver that stops answering within minutes. And the host
writes no alert issue ([operations.md](../operations.md) §4): mail is
the one path that delivers a finding. A check that
stops running is reported by its check-in's timer (step 5), which
reaches Home Assistant directly. What that timer cannot report is the
homelab host itself stopping: Home Assistant is a domain on the same
host and stops with it.

### 1.7 Sony's names, blocked for one client

**The PS4 has the internet as any device has, and nothing of Sony's.**
What holds that is a list of Sony's names that somebody else keeps up to
date, which the proxy fetches and serves, as rules for the PS4 alone, at
`http://10.0.5.180/sony.txt` (`conventions.gateway.SONY_LIST_URL`):

    ||playstation.net^$client=192.168.80.241|192.168.80.242

Both resolvers hold it as one of their filter lists, which the `dns`
stack declares, and each fetches it once a day. They also block AdGuard
Home's own `playstation` service for the PS4, which holds some names that
this list does not, and by rules of our own some names of Sony's known to
be in neither, `playstation.org` among them, under which some of the
console's updates are served (declarative/dns.md §3).

**The PS4 is left to ask those two over IPv4.** Over IPv6 they see an
address that no line names, and a resolver outside holds none of this. So
the gateway refuses it both, and its own resolver as well (§4.2 rule 12).

**What stays open.** A name of Sony's that is in none of these is
answered. An address of Sony's that the PS4 already holds is reached,
since a rule by address would take other sites on the same content
networks with it. And a resolver asked over TLS or HTTPS is not refused:
the PS4 has a setting for neither, and an application that brings one asks
it for its own names.

**The proxy stands between because a published list names no client.** A
list that AdGuard Home fetches by address applies to every client, and it
has no setting that narrows one. A rule inside such a list may name its
clients with `$client`, which is what the proxy adds.

**The PS4 is named by its addresses**, `conventions.PS4`, one for each of
its two network interfaces. A resolver stands on the container VLAN, and
of a client on another network it sees the address and not the MAC. The
controller holds each address for its interface (§4.2 rule 8). A resolver
keeps the addresses that its copy of the list was made with until it next
downloads one. So once a change of `conventions.PS4` is applied, the lists
are refreshed on each resolver's page, by "Check for updates" under
Filters. Until then the new address is open, and whoever is given the old
one is blocked.

**The names** are the `sony` category of
[v2fly/domain-list-community](https://github.com/v2fly/domain-list-community),
which holds Sony's and PlayStation's domains and the two top-level domains
that are Sony's own. Its file includes other files, so the proxy takes a
flat copy, [rebuilt daily](https://github.com/MetaCubeX/meta-rules-dat)
by another project (`container.SONY_SOURCE_URI`), one `+.<name>` a line.
Nothing of the list is kept in this repository, and a name added there is in the next answer here.

**No line leaves the proxy without its client**, since that line would
block its name for the whole home. The answer is written by the proxy, one
line for each name, and what the source sends is only searched for names:

-   **A line that is not `+.` and a name is passed over**, whole, a rule in
    another list's syntax included. So the most that the source can do is
    to block a name for the PS4.
-   **A file without `playstation.net` is an error**, an empty one
    included, answered `502`. So is an answer that holds no file, or none
    at all, with `500`. A resolver that is answered an error keeps the
    list it has, and one that has none yet refuses to add it, which fails
    the run of `dns` (declarative/dns.md §3).
-   **Nothing the source sends runs as a template.** Caddy runs what a
    template includes as a template too, with the delimiters of the one
    that includes it (`funcHTTPInclude` and `NewTemplate`, Caddy 2.11.9),
    and it does so in the process that serves every name of §1. Such a
    template could read the environment and the files under the working
    directory, use memory without bound, or answer `200` with no line. So
    the proxy asks GitHub's API, which answers in JSON, and its
    delimiters are `""{` and `}""`. The first stands in no JSON: there,
    the second of two quotes in a row ends a string, and no opening brace
    follows the end of one. That holds for every text of the source's in
    the answer. Where the path is no plain file, GitHub writes the names
    in a directory there, or the target of a link. A file fetched as it is could hold any delimiter.
    The API sends a file's content in base64, which the proxy decodes once
    the answer has been run.

**GitHub answers 60 such requests an hour** from one address with no
account, and the home's devices share that. A request beyond them is
refused, which is an error like the others. The proxy keeps no copy, so
each request for the list is one of them.

`tests/test_sony_list.py` runs the rendered file in the image the gateway
is pinned to. `gateway-health` reads daily that the list is served (§1.6,
reading 15).

## 2. ZeroTier network design

Architecture.md §5.3 decides *where* the overlay terminates (the UDM)
and *what governs it* (ZeroTier Central config in the `physical` stack
via the bridged `zerotier/zerotier` provider). This section is the network-level
design: roster, addressing, routes, flow rules, managed DNS, MTU, and
cutover.

**The overlay is a component of its own, `Overlay`, beside the
gateway's and not under it** (`components/overlay/`). It declares the
configuration of a network several machines belong to, and the gateway
is one member. The gateway's own half — its forwarding, its BGP
configuration on the controller, and the container its daemon runs in
— is the gateway component's: it is configured on the device rather
than at Central, a different system told a different thing (§2.2,
"There is no router object"). The two components meet only in
`conventions`, where the roster says which address the gateway answers
at.

**`Overlay` declares no policy.** The flow-rule program arrives as a
parameter, composed by `components/overlay/flow_rules.py` from the
destinations its caller hands it, because what confines a run is a fact
about how continuous integration reaches this site rather than about
the network (§2.3). That module holds the whole program text,
ZeroTier's own parts included: the tag declaration, the stock base
filter, the final `accept`. One program in one language split across
two modules would cost a reader more than the split buys.

### 2.1 Member roster & addressing

The roster is **`conventions.overlay.ROSTER`**: one entry per member
this program admits, carrying the name Central shows, the `role` tag,
the member's overlay address, and — for a device that minted its own
identity — its node id.
It lives in `conventions` rather than in one stack's data because two
stacks decide from it and neither owns it: `physical` declares the
membership from it, `dns` publishes the `*.zt` host block from it, one
A record per entry (declarative/dns.md §2), and `conventions.hosts`
binds each declared host's overlay entry, where it has one, from the
same roster so `dns` derives overlay public `A` records and
tunnel-scoped host rewrites without duplicating addresses. A member is therefore admitted and named
by the same declaration, and a device that leaves the overlay leaves
both together.

**An entry is the whole of this program's admission**, which is what
makes that tuple a census rather than a list. A node id is minted by
the device and never changes, so it is an identity rather than a
setting, and it is recorded here beside the address; there is no
configured mapping to cross-check the roster against, and this program
admits nothing undeclared to reach the final `accept` (§2.3); the
legacy cluster's CI is admitted outside it (below). Two shapes carry an
entry: `EnrolledMember` for a device that arrived with an identity,
`GeneratedMember` for the two whose key material this program creates
in state — so a generated member with a node id written down is a
combination that does not type-check rather than one something has to
refuse. The roster's own invariants — names, node ids and addresses
unique, every address inside the overlay subnet, the gateway at
`10.144.1.1`, every route's next hop a roster address, the roster no
larger than multicast reaches — are held by the test suite and by
nothing at run
time: the roster is static code, so a run cannot break what a test did
not already catch.

**The ceremony records the gateway.** Its node id does not exist until
the ZeroTier daemon — a container service this stack delivers — has
run once on the device, so §2.5 step 2 reads that id off the device
and records the entry as a commit. The entry declares the gateway's
member and publishes `udm.zt`, as every other entry does for its own
device.

**Every roster member is placed; none draws from the pool.** A pool
address would move, and the flow rules and DNS records naming it would
not move with it. The gateway's address and the two
continuous-integration ones are this repository's decision; the rest
are the assignments Central already made, recorded on the entry and
re-declared as static from there. A member whose display name contains a space keeps it: the
record helper lowercases and hyphenates the DNS label, rather than the
device being renamed in Central.

**The legacy cluster's CI joins outside the roster until kluster-code
retires** (`kluster-ops#79`). Its preview and deploy pipelines join this
network with a fresh identity per job, authorize it at Central with a
Central token held as a secret of that repository, and delete the
member when the job ends. This design rejects the mechanism for its own
CI (§2.6); the legacy cluster's stays because that cluster is trusted
until it retires, the residual
[threat-model.md](../threat-model.md) §2.9 accepts. No entry admits
such a member and no flow rule names it, so it reaches the final
`accept`, a personal member's reach (§2.3). It is a Linux client on its
defaults, so it installs the subnet route alone (§2.2).

**The assignment pools are what the roster leaves.** Central hands such
a member an address out of the network's IPv4 assignment pools, so a
pool holding a placed address could give a legacy job the gateway's —
the next hop of the tunnel — a CI identity's, or a person's. The pools are therefore derived and never written down:
every host address of `10.144.0.0/16` less the addresses the roster
places and every route's next hop
(`conventions.overlay.assignment_pools`). The suite holds the
relation rather than the ranges: no placed address falls inside a pool,
every pool sits inside the subnet, and an entry added inside a pool
takes its address out of it. The pools govern only what is drawn after
they are written: a member already holding an address keeps it, and no
static assignment is checked against another member's, so an address
placed while a live legacy job holds it is shared until that job deletes
its member.

| Member | role tag | Notes |
| --- | --- | --- |
| `udm` | `infra` | The gateway: a static managed address, and the next hop of the default route, the tunnel (§2.2). Its entry holds the node id its daemon minted, which §2.5 step 2 reads off the device. |
| `Aetf-Arch-Homelab` | `infra` | The homelab host: a plain member, never a router, which accepts only the overlay's own prefix from the controller (§2.2), and the recovery side-door (§3). The one address the flow rules and the libvirt session look up rather than take from a constant. |
| `Aetf-Arch-VPS` | `infra` | The legacy deployment. Its entry leaves the roster in Wave F, no later than the machine is cancelled (cluster/migration.md §4). |
| `ci-physical` | `ci` | The `physical` stack's identity: `plan-physical`, `up-physical`, and `drift-physical` join with it. Identity generated in state (`zerotier_identity`), private key an Environment secret; `zt-physical` keeps it live in one job at a time (§2.6). IPv4-only (§2.3). |
| `ci-dns` | `ci` | The `dns` stack's identity: `up-dns`, the drift matrix's `dns` entry, and a pull request's join proof `join (dns)` join with it — the LAN-touching work is the AdGuard pair's configuration (declarative/dns.md §3). A pull request's previews of `dns` dial nothing over the overlay and do not join (ci.md §2). Same generation, its own confinement (§2.3), serialized by `zt-dns` (§2.6). IPv4-only (§2.3). |
| Personal devices | `personal` | Phones and laptops, each named in the roster. Full access — parity with sitting on the LAN — and the escape hatch: the tunnel into the home, which the device opens itself. Whether a device holds the tunnel and applies its resolver (§2.2, §2.7) is its own setting, decided on the device: not a roster field, because the controller can neither read nor set it. |

### 2.2 Managed routes

**The overlay is the management network, the return path of the CI
runs, and a person's escape hatch.** It is a transport: no service's
declared path crosses it, and the cluster serves nothing at an overlay
address. The escape hatch is the tunnel, a default route through the
gateway that a device installs only by its own setting and that makes
the device a home client. No managed route names a home prefix. The
rule is architecture.md §5.3's, restated here.

The test of the rule: **with ZeroTier stopped on every machine, every
service answers as before, from home and from the internet.** What
stops is the runs of `physical` and `dns`, the escape hatch, and every way
from away to manage the home but a host's ssh from the internet (§4.2
rule 10).

The route table is **`conventions.overlay.MANAGED_ROUTES`**, and it is
everything the network carries: the network's routes are declared in
full, so a route the census lacks is a route the next update of the
network deletes at Central. Each row is `{target, via}`:

| Route | Target | Via |
| --- | --- | --- |
| The overlay's own subnet | `10.144.0.0/16` | None. This is the route ZeroTier installs on every member's own interface, and **it is what gives a member its address at all**: the controller pushes a member's static assignment only when some route's target contains it, with the prefix length of the longest such route, so a table without it hands every member no address at its next configuration refresh. |
| The tunnel | `0.0.0.0/0` | `10.144.1.1`, the UDM member. A device installs it only by its own setting (below). |

The suite holds the table's shape rather than its rows: the longest
route holding each roster address has no `via`; no route but the
default one overlaps a home network or the `lan` pool; the one route
with a `via` is the default route, and its next hop is the gateway's
entry; and every next hop is an address the roster places, which
`Overlay` also refuses to be built without.

**A route only one run needs is that run's own**, installed by the step
that joins it, for the addresses the run dials, and never a row of this
table. The `dns` runs dial the two resolver APIs on the container VLAN,
and their join installs a host route to each through the gateway
before the stack runs ([framework/ci.md](../framework/ci.md) §2). The
flow rules already admit `ci-dns` to exactly those two addresses on the
API port (§2.3), so the route grants nothing they do not.

**The legacy cluster's pod subnet is not on the table.** Its flannel
runs in `host-gw` mode over the homelab host's overlay interface and
installs the route to the VPS's pods on that host itself.

**There is no router object.** ZeroTier's model is an emulated switch:
a route is `{target, via}` on the *network*, and `via` is nothing but
an address belonging to some member. That member forwards because
forwarding is configured on the device, not because the controller
made it a router — ZeroTier has no concept of one. So the UDM is told
two separate things by two separate mechanisms: the route table here,
and its own forwarding configuration on the box (§1). The rest of the
mechanism follows from that, and is worth stating because the
intuitive answers are wrong:

-   **Routes reach every member, not the ones that need them.** The
    controller hands the whole network configuration, routes included,
    to each member as it joins or refreshes. No setting at Central
    scopes a route to some members.
-   **Each member installs them into its own operating system**, gated
    by client-side settings: `allowManaged`, on by default for private
    ranges, and `allowGlobal` and `allowDefault`, both off. A
    default-route target is decided by `allowDefault` alone, before any
    scope test (`OneService::checkIfManagedIsAllowed`, at the 1.16.2
    release the repository's ZeroTier action pins), so with it off the
    route is not installed, at home or away.
-   **Nothing on the member asks whether anyone holds `via`.** The
    client skips a route only when its settings refuse the target, when
    `via` is one of the member's own addresses — so the gateway never
    installs the route it is the next hop of — when the member holds no
    address of the target's family, or when the route is the one a
    managed address already implies (`OneService::syncManagedStuff`). A
    route deleted on the member by hand comes back at the client's next
    interface pass, so `ip route del` is no way back.
-   **A desktop that opens the tunnel installs it as two halves.**
    `0.0.0.0/1` and `128.0.0.0/1` through the gateway
    (`osdep/ManagedRoute.cpp`), only while the node is online. They win
    over the system's default route on prefix length, lose to every
    connected subnet, and go when ZeroTier stops.
-   **The return path is not part of this at all.** A managed route
    fixes one direction. A reply from a home subnet comes back because
    the UDM is that subnet's default gateway; a reply from the internet
    comes back because the uplink's source NAT masquerades an overlay
    source as it does any other (§4.1).

**Who installs the tunnel**:

| Member | What decides | With the setting off |
| --- | --- | --- |
| Linux, macOS, Windows | `allowDefault`, per network, off in a new network's settings (`zerotier-cli set <network id> allowDefault=1`, or Allow Default in the tray menu) | Nothing is installed. |
| Android | Route Via ZeroTier, per network, in the app's network page | The default route is skipped; the system's VPN gets the overlay subnet and the multicast range (`kaaass/ZerotierFix`, `ZeroTierOneService.java`). |
| The homelab host | Its `allowManaged=10.144.0.0/16` (below) | Refused whatever `allowDefault` says: an entry of that list admits a target it contains with a prefix no longer than the target's. |
| The gateway | The route's `via` is its own address, and its `allowDefault` is declared off (below) | Never installed. |
| The VPS, the CI runners | Linux clients on their defaults, a runner joining fresh each run | Nothing is installed. |
| iOS | Not established: the app is closed source, and no roster member is known to be one | |

So **a member that has not opted in holds the subnet route alone**, at
home or away, and its routing table is the one it would have with no
tunnel declared. The setting is per network, so a device that joins a
network this program has just made starts with it off, whatever it held
for another.

**What the gateway does with the tunnel's traffic.** It forwards it:
`zt*` interfaces match no zone, so what a member sends rides FORWARD's
default `ACCEPT` (§4.1), to the internet and to every home subnet, and
the Central flow rules are its only policing layer (§2.3). The replies
meet the zone policy of the side they enter from, which admits them
(§4.1). **The tunnel reaches the home subnets, and that
is intended**: it is the escape hatch's general form, what reaches a
raw port, a passthrough row, a device's own page and the home
resolvers. A personal member is trusted at the network layer
([threat-model.md](../threat-model.md) §2.9), and a managed route
distributes without authorizing, so the tunnel hands that member a
path its reach already allowed. A CI identity gains nothing by it: its
drops precede the final `accept` (§2.3), so a runner that installed the
route would have it dropped at the first hop.

Under the tunnel a home machine that is itself a member — the homelab
host — is dialed at its overlay address. Dialed at its LAN
address, the request goes through the gateway and the reply returns
directly over that machine's own overlay interface, so the gateway sees
half a flow. Alice and bob enforce this automatically for the declared
hosts that are members (`homelab`, and the alias `nas`, bare and under
`h.ucw.phd`), answering clients in `10.144.0.0/16` with the host's
overlay IPv4 alone instead of its home addresses (declarative/dns.md
§3). Every other flow the gateway forwards enters and leaves by
the same pair of interfaces in both directions, and arrives on the
overlay interface from an overlay source, which a strict reverse-path
check passes.

**A home machine that is no member is dialed at its home address, from
the tunnel as from home.** Home Assistant is one, and this is how it is
reached while the cluster is not: in a browser at `http://haos:8123`, at
home and from away by a device that opens the tunnel, where alice and
bob answer with its address on the IoT VLAN. The full name,
`haos.h.ucw.phd`, is for what is no browser: a browser asks for every
full name under `.phd` over HTTPS, and Home Assistant serves plain HTTP.

**From home, another machine's overlay address is reached by a member
alone.** A member sends to it over its own overlay interface. A home
machine that is not on the overlay sends to its default gateway, which
refuses the connection at once (§4.2 rule 11). Forwarded, it would stall
where the member has a leg on the client's own network: the member
answers over that leg, and the gateway again sees half a flow. From
another home network the answer would come back through the gateway and
the connection stand. The refusal ends that too. The gateway's own
overlay address answers from home, member or not.

**The tunnel's limits**:

-   **IPv4 only.** The network assigns no IPv6 (below), so a desktop's
    IPv6 stays on its own network, and the tunnel gives reach, not
    concealment. On Android a VPN that adds no IPv6 address, route or
    server blocks that family for its apps, and the app adds none, so a
    connected phone has no IPv6 with or without the tunnel.
-   **A Linux client** sets `net.ipv4.conf.all.rp_filter=2` before it
    opens the tunnel (ZeroTier's exit-node page).
-   **At home** an opted-in device sends everything outside its own
    subnet through the gateway's ZeroTier process, and an Android phone
    its own subnet too. It works and is slower; the setting is turned
    off at home.
-   **Capacity** is the UDM's uplink and its ZeroTier process, which
    forwards in user space. The tunnel is sized for one person's
    temporary use.
-   **The gateway unreachable while a device holds the tunnel** leaves
    that device with no network until the setting is off. Nobody else
    is touched.

**A member that serves from a home subnet accepts from the controller
only the overlay's own prefix**, by `allowManaged=10.144.0.0/16` in its
`networks.d/<network id>.local.conf`. The client reads an `allowManaged`
value that is not a boolean as a comma-separated list of prefixes,
passes the managed address and the route with no `via`, and refuses
every target outside the list, the default route included. So for the
machine that serves storage and hosts the worker, "Central holds no
home route" becomes "this host cannot take one". The value is the
overlay's own subnet rather than a list of prefixes to refuse, so a
route added to the census by mistake is refused with no change on the
device. The setting is the device's, as `allowDNS` is (§2.7), so no
roster field carries it. The homelab host is the instance this
repository states it for, because it is also the way in when the
gateway's `zerotier` machine is down (§3), and its configuration
management declares the file ([homelab-host.md](homelab-host.md) §4).

**The gateway's own settings are declared in the same file** under
its daemon's state (§1): `allowManaged=1`, `allowGlobal=1`,
`allowDefault=0` and `allowDNS=0` (`container.OVERLAY_SETTINGS`).
`allowManaged` keeps its overlay address and the overlay's subnet.
`allowGlobal` admits a managed address or route in global scope, which
is every IPv6 address outside `fc00::/7`, `fe80::/10` and `ff00::/8`:
with it, the gateway takes a global address the network assigns it and
the connected route to that address's prefix, which is the route a
reply to a holder of a global overlay address finds. While every
managed route is IPv4 (below), the network assigns nothing global and
the setting admits nothing. `allowDefault` is off because the gateway
is the default route's next hop and never its user, and `allowDNS` is
off as it is on every Linux member, where it changes nothing (§2.7).
No line has to be put back before each start, as the homelab host's
must: the file is bound read-only from the deployment, so neither
`zerotier-cli set` nor a repeated `zerotier-cli join` rewrites it, and
the next start reads the declaration whatever was set by hand.

**Every managed route is IPv4, and the pool's ULA /64 is deliberately
not among them.** The overlay assigns no v6 address to any member
either (`assign_ipv6s` has all three schemes off), and the two facts
are one decision: the CI confinement rules in §2.3 end in a `drop`
pair, and a member holding a v6 assignment would have that pair eat
its own ICMPv6 neighbor discovery. Nothing on the overlay is reachable
over v6 that is not reachable over v4, so the single-family overlay
costs nothing and is what makes the confinement complete.

### 2.3 Flow rules — confining the CI members

Each continuous-integration identity reaches what its own stack calls
and nothing else: `ci-physical` the UDM's SSH (the device-files push),
the UDM's UniFi Network API (443, the UniFi OS proxy — the unifi
provider's controller calls, declarative/physical.md §4) and the
homelab host's SSH (the libvirt session); `ci-dns` the two AdGuard
APIs, on the port an instance's configuration is written through
(`components/dns/resolver.py`) and not the port its first-run setup
answers on, so a run from CI can configure a running instance and can
neither see nor set up one in first run (§3). One leaking buys
neither the LAN nor the other's reach.

**No leg names a Talos node**, the worker included, because no run
dials one over the overlay. Every Talos call the `physical` stack
makes is dialed at the balancer (`stacks/physical.py`, `TalosDay1`),
over IPv4 from wherever the run is, and names its node by an address
the node holds. The worker's configuration apply names the worker's
cluster-VLAN address, and whichever control plane answers forwards the
call over KubeSpan; the health check names the worker the same way and
reads Kubernetes at the balancer. So a run needs nothing on the
cluster VLAN, and the overlay carries no route to it (§2.2): a person
reaches it through the tunnel.

Facts about the rules engine that shape the draft (docs.zerotier.com
/rules; ZeroTierOne 1.16 `node/Network.cpp`; quirks from ZeroTierOne
#2200):

-   **Evaluation is distributed and stateless**: every packet is
    evaluated independently at both sender and receiver; there is no
    connection tracking, so each allowed flow needs its **return-leg
    mirror rule** (dport on the outbound leg becomes sport on the
    reply).
-   **`ztsrc`/`ztdest` match the node address of the packet's two
    ends**, and the draft names each confined identity by them. At a
    receiver, `ztsrc` is the peer the packet is authenticated as and
    `ztdest` the receiver itself. At a sender, `ztsrc` is the sender and
    `ztdest` comes from the frame's destination: a multicast is
    filtered once with no receiver, where `ztdest` matches nothing, and
    then once per recipient. Nothing a member sends or withholds
    changes either.
-   **A tag cannot confine a member that does not cooperate.** A tag is
    a credential the member pushes to its peers, and a peer admits a
    member on its certificate of membership alone, so a member that
    never pushes its tag is judged with that tag unknown: a `tseq`
    rule fails at the receiver, and from ZeroTier 1.14 a sender skips a
    drop that matched only on an unknown `treq` (`skipDrop`). A holder of a leaked CI
    identity who withholds the tag would pass every tag-keyed drop and
    reach the final `accept`. The draft therefore has no tag matcher at
    all; the `role` tag says what a member is, for Central's display
    and the roster, and decides nothing.
-   **Routed traffic keeps its pre-forward destination**: a packet for
    a LAN host rides the overlay with ethernet dst = the UDM member but
    IP dst = the LAN address, so `ipdest` matches LAN CIDRs directly.
    (Confirmed by the engine model; still on the §2.4 checklist.)
-   **#2200, designed around**: `not` combined with tag or IP/port
    matchers inverts missing-information zeros and misfires across
    address families — **the draft uses positive matches only** (the
    stock ethertype base filter is the sole exception, it predates and
    survives the quirk). ARP whose sender holds the address it claims
    is accepted ahead of every IP and node-address matcher; only ARP
    that fails that check reaches the ARP drops below.
-   **`chr ipauth` is the engine's address-ownership check**: it holds
    when the packet's sender address — the IPv4 source, or an ARP
    packet's sender address — is covered by the certificate of ownership
    the network controller issues each member for the addresses
    assigned to it. The receiver judges it against the sender's
    certificate, not the sender's word. A missing certificate drops:
    a run drops the UDM's ARP until the UDM's certificate has arrived. The UDM pushes it, with its tags and
    its membership certificate, ahead of its first frame to the run, so
    the gap is bounded and the run's next ARP retry recovers (§2.4
    item 4). A reply the UDM
    forwards from a LAN host carries an address no member holds, so a
    network-wide check (the documentation's `not chr ipauth` example)
    would cut every routed reply; the draft scopes it instead.

Draft (`flow_rules` string on the `zerotier_network` resource; IP and
port literals come from `conventions`, and the two node addresses are
the ones `Overlay` mints for the CI identities, rendered into the
program by the component — `test_flow_rules` holds this block equal to
the rendered program):

```text
tag role
  id 1000
  default 0        # personal — see roster discipline in §2.1
  enum 0 personal
  enum 1 infra
  enum 2 ci
;

# stock base filter: IP + ARP only
drop
  not ethertype ipv4
  and not ethertype arp
  and not ethertype ipv6
;

# ARP: a sender that holds the address it claims passes; any other
# ARP is dropped where a CI identity sends or receives it.
accept ethertype arp and chr ipauth;
drop ethertype arp and ztsrc  <ci-physical-node>;
drop ethertype arp and ztdest <ci-physical-node>;
drop ethertype arp and ztsrc  <ci-dns-node>;
drop ethertype arp and ztdest <ci-dns-node>;
accept ethertype arp;

# CI confinement: each identity, by node address, reaches its own
# stack's targets, each flow as outbound leg + return leg. A run sends
# only from its own address; a reply from a member's address passes
# only from that member. The AdGuard replies are routed, from
# addresses no member holds, so their return leg carries no ownership
# check.

# ci-physical: UDM SSH, the UDM's UniFi Network API, the homelab host's SSH
accept ztsrc  <ci-physical-node> and ipdest <udm-zt-ip>/32     and dport 22          and chr ipauth;
accept ztdest <ci-physical-node> and ipsrc  <udm-zt-ip>/32     and sport 22          and chr ipauth;
accept ztsrc  <ci-physical-node> and ipdest <udm-zt-ip>/32     and dport <unifi-api> and chr ipauth;
accept ztdest <ci-physical-node> and ipsrc  <udm-zt-ip>/32     and sport <unifi-api> and chr ipauth;
accept ztsrc  <ci-physical-node> and ipdest <homelab-host>/32  and dport 22          and chr ipauth;
accept ztdest <ci-physical-node> and ipsrc  <homelab-host>/32  and sport 22          and chr ipauth;

# ci-dns: the AdGuard APIs (alice, bob)
accept ztsrc  <ci-dns-node> and ipdest <adguard-alice>/32 and dport <adguard-api> and chr ipauth;
accept ztdest <ci-dns-node> and ipsrc  <adguard-alice>/32 and sport <adguard-api>;
accept ztsrc  <ci-dns-node> and ipdest <adguard-bob>/32   and dport <adguard-api> and chr ipauth;
accept ztdest <ci-dns-node> and ipsrc  <adguard-bob>/32   and sport <adguard-api>;

# nothing else from a CI identity, and nothing towards one
drop ztsrc  <ci-physical-node>;
drop ztdest <ci-physical-node>;
drop ztsrc  <ci-dns-node>;
drop ztdest <ci-dns-node>;

# personal + infra: unrestricted (LAN-posture parity)
accept;
```

The `drop ztdest` lines also mean nothing may *initiate* toward a CI
identity — it is a client only.

**Where a run is involved, a member speaks only for its own
addresses.** The unifi provider does not verify the controller's
certificate (`ALLOW_INSECURE` in `components/gateway/unifi.py`,
architecture.md §4.1), so whatever completes a handshake at the UDM's
overlay address receives the controller's API key. The ownership
checks are what keep that the UDM: another member can neither answer a
run's ARP for `<udm-zt-ip>` — which would also put it on the path of
the routed AdGuard calls, whose replies no ownership check can cover —
nor reply to a run from that address. Traffic with no run at either end
keeps the LAN's posture, spoofing included, as the final `accept`
gives it. A member the rules do not name has the final `accept`'s
reach, which is why the roster discipline in §2.1 exists: this
program authorizes no member the roster lacks, and names every CI
identity the roster carries, which the suite holds. The legacy
cluster's self-authorized CI members are the exception §2.1 names, and
they have that reach. A rotated CI identity's old member record is
deleted before its successor is created (the member's `replace_on_changes` and
`delete_before_replace`), because the rules name only the node
addresses they are rendered over, and an old record left authorized
would be a member no rule confines.

**Personal traffic and local discovery are untouched.** The overlay is also
the personal devices' network segment, so the rules must not break
LAN-style behavior between them — and they don't: every drop above
names a CI identity's node address, and the one accept that names none passes
only ARP whose sender holds its address; all other ARP reaches
`accept ethertype arp`, and all other traffic falls through to the
final `accept`. Multicast discovery (mDNS to `224.0.0.251` /
`ff02::fb`, SSDP) and IPv4 broadcast ride ethertype ipv4/ipv6, pass
the base filter, and reach the final accept like any unicast. What
discovery *does* depend on, declared rather than assumed:

-   **Network multicast settings** are explicit fields on the
    `zerotier_network` resource: broadcast enabled, and
    `multicast_limit` ≥ the roster size (the default 32 is ample
    today; the constraint is recorded, so roster growth cannot
    silently break discovery).
-   **The CI members stay IPv4-only**: each one's `drop` pair would eat
    its own ICMPv6 neighbor discovery if it ever received a v6
    assignment — a constraint on the roster entry, not a rule
    change.

**Boundary fact**: discovery across the overlay↔LAN boundary does not
work and never did — link-local multicast does not cross a routed
hop, and the tunnel carries unicast only. An overlay member
discovers other overlay members, not LAN devices. If that is ever wanted,
the shape is an mDNS reflector on the UDM spanning `zt*` and the
VLANs — deliberately not designed in.

These Central rules are the **only policing layer** for what a member
sends — the UBIOS firewall does not classify `zt*` interfaces and
forwards what enters on them on default ACCEPT (architecture.md §5.3).
What the gateway forwards to a member meets the zone policy of the side
it enters from (§4.1).

### 2.4 Verification

The items below are the census of what the overlay must be shown to
do, and each is read in one or more of three places:

-   **A scratch network, before the cutover window** (§2.4.1):
    everything the rules engine decides. The network is made with the
    composed program on it (§2.5), so every member that joins, the
    household's devices among them, is judged by it from its first
    frame.
-   **The real gateway, after the ceremony's step 4 and before the `dns`
    stack's first `up`** (§2.4.2): what only the device's kernel and
    services show. It comes before the identity sync, which hands the
    `dns` identity to every pull request's preview
    ([threat-model.md](../threat-model.md) §3.1), and against the holder
    of an identity the flow rules are the whole defense.
-   **The identity sync's own reading**, the drift run of
    [gateway-cutover.md](gateway-cutover.md) §8.3: items 4 and 7 on the
    path they describe, a hosted runner joining the real network. They
    are read off the ZeroTier action's readiness line for the gateway,
    in every job that joins with the `physical` identity: its `wait_for`
    names the gateway's shell, `10.144.1.1:22`, beside the homelab host's,
    and the wait ends once both have answered. They are availability rather
    than confinement, so the sync may carry them: the deploy chain stays
    disabled until that reading passes.

**Why the halves fall there.** Evaluation is distributed: every frame
is judged by the sender's daemon and by the receiver's (§2.3). So every
confinement property is a property of the program and of the release
the two daemons run, and a stand-in running the device's own image
carries the device's end of every leg. What a stand-in cannot carry is
the device's kernel and services, and a hosted runner's path to the
device.

1.  **Each CI identity reaches exactly its own identity's targets** —
    `ci-physical` the gateway's SSH and UniFi API and the homelab host's
    SSH, `ci-dns` both AdGuard APIs — including the **return leg**: the
    rules are stateless, so a connection that completes and returns the
    listener's banner proves both directions.
2.  No CI identity can ping or reach any other LAN address through the
    routes, or reach a `personal` member directly.
3.  `ipdest` LAN-CIDR matching on routed (pre-forward) destinations
    behaves as modeled.
4.  First-packet behavior after a fresh join (a run's first ARP can
    meet the gateway's before the gateway's certificate of ownership
    arrives, §2.3): the connection succeeds on retry within normal
    client timeouts.
5.  Personal members are unaffected: full reachability, ARP and
    neighbor discovery intact.
6.  Local discovery between two personal members over the overlay (an
    mDNS query/response round trip) works with the rules applied —
    exercises the multicast settings and the final-accept fallthrough
    together.
7.  **Join latency**: a fresh CI member's join→SSH-reachable time
    against the gateway (how the path forms, and the measured time:
    §2.6).
8.  **Address ownership and the controller door**, in three parts. The
    first: items 1 and 4 pass with the program's `chr ipauth` matches in
    place, which holds only if Central issues each member a certificate
    of ownership for its assigned address, as the controller source
    does; and the controller's API answers at the gateway's overlay
    address over a handshake that does not verify its certificate, the
    connection `controller_provider` builds. The second: the gateway
    sends its ARP towards a run from its overlay address and never from
    one of its LAN addresses — a request naming a LAN address is what
    the program drops at the run, and the AdGuard calls would fail with
    it. The third: no other member can answer a run's ARP for the
    gateway's address.
9.  **Each identity is confined by its node address, whatever its tag
    says.** A member whose tag says `personal` is judged as one that
    withholds its tag: `tseq role 2` fails at the receiver and
    `treq role 2` does not match at the sender (§2.3), so no modified
    client is needed to stand in for a member that withholds it.

Where each is read:

| Item | On a scratch network (§2.4.1) | On the real network |
| --- | --- | --- |
| 1 | every leg of both identities, with the negative half: each reaches nothing the other's legs name | §2.4.2: the doors at the overlay address, and the resolvers over the run's own route; gateway-cutover.md §8.3: `ci-physical`'s legs, with its real identity |
| 2 | whole | — |
| 3 | whole | none of its own; §2.4.2's resolver reading implies it |
| 4 | a CI stand-in's first dial after its first join, against a gateway stand-in running the device's binary | gateway-cutover.md §8.3: the gateway's readiness line of the `physical` join |
| 5 | whole | — |
| 6 | whole | — |
| 7 | none: a stand-in measures its own NAT, not a hosted runner's path to the device's un-NATed socket (§2.6) | gateway-cutover.md §8.3: the seconds on the gateway's readiness line. Not a gate (§2.6) |
| 8 | the first part's ownership half, and the third part with its control | §2.4.2: the first part's controller door, and the second part, read on the device |
| 9 | whole, with its control | — |

**The scratch half runs again, before the change is applied, for any
change to the program that adds a matcher or a kind of leg it has not
had**, for the reason it runs before the window: once applied, the
program judges every member. It is the engine's counterpart of the
suite's reading of the program, which refuses a matcher it does not
model (`tests/overlay_flow_rules.py`).

#### 2.4.1 The engine's half: a scratch network, before the window

**The same program over scratch addresses, not the same text.** The
program is a pure function of the gateway's and the homelab host's
overlay addresses, the resolvers' site addresses, and the node addresses
of the members it confines: `flow_rules` takes the addresses, and
`FlowRules.render` fills in the node addresses. The scratch
addresses are production's with one octet moved:

| What | Production | Scratch |
| --- | --- | --- |
| overlay subnet | `10.144.0.0/16` | `10.145.0.0/16` |
| gateway | `10.144.1.1` | `10.145.1.1` |
| homelab host | `10.144.180.10` | `10.145.180.10` |
| `ci-physical`, `ci-dns` | `10.144.2.1`, `10.144.2.2` | `10.145.2.1`, `10.145.2.2` |
| container VLAN; resolvers | `10.0.5.0/24`; `.3`, `.4` | `10.1.5.0/24`; `.3`, `.4` |

Rendered over the same node addresses, the scratch program with
`10.145.` read as `10.144.` and `10.1.5.` as `10.0.5.` is the stack's
program byte for byte, which `tests/test_overlay_probe.py` holds. The
alternative, the homelab host on two networks with one subnet, puts a
second interface carrying `10.144.0.0/16` on a production host that is
the recovery side-door (§3), and its text would still differ in the node
addresses.

**The pools are derived, not substituted.** The rosters differ, so the
scratch network's assignment pools are no translation of the stack's:
they are the same derivation over the probe's roster and routes —
every host address of the scratch subnet less the stand-ins' addresses
and the scratch gateway's (§2.1). The component draws them from the
routes it is handed, the subnet of the one with no `via` less every
next hop, so the probe's scratch routes are all it takes. No stand-in
draws from the pools, each being placed; what they add is a list of
several ranges taking the same round trip the stack's will.

**What it proves**, for the release the production daemons run at the
two ends that judge a run's frames: each rule as both ends evaluate it.
That is the legs in both directions, the drops, confinement by node
address whatever the tag, the ARP ownership checks, routed traffic
matched on its pre-forward destination, personal traffic and discovery
untouched, and the first-packet behavior of the device's daemon.

**What it does not prove, and what does:**

-   That the production program names the production members. The
    suite holds that the stack composes it from the roster's and the
    census's addresses, and that ZeroTier's compiler takes it
    (`tests/test_physical_stack.py`, `tests/test_flow_rules_compile.py`).
-   That it names the identities CI holds. One value feeds both: the
    program is rendered over the minted node addresses and each member is
    written on the same one (`tests/test_overlay.py`), so an identity
    Central admits is an identity the program confines. The drift run of
    gateway-cutover.md §8.3 reads it live.
-   That Central holds that program: the refreshed preview that follows
    the run which makes the network (§2.5 step 1).
-   The device's kernel and services: §2.4.2. A hosted runner's path:
    gateway-cutover.md §8.3.
-   The other members' own clients. The program names no tag, so nothing
    in it depends on the release at their end (§2.3).

**The probe** is a throwaway Pulumi project in the form of
gateway-cutover.md §3's controller probe, and its program is `Overlay`
itself over a scratch roster, the scratch route table and a scratch DNS
block. Its roster is a `GeneratedMember` per stand-in, so the
component mints every stand-in's identity in the probe's state as it
mints the CI identities in production; the CI stand-ins carry the names
`flow_rules` confines. Each identity's private key is exported as a secret under the
stand-in's name, as the stack exports the CI ones.

Two configuration keys change the program, and only for the controls.
`ciDnsRole` defaults to `ci`, and item 9 sets it to `personal`.
`control=tags` replaces the closing node-address drops with
`drop tseq role ci;` and `drop treq role ci;`, and `control=arp` removes
the ARP node-address drops. Each control is a rule program wrapping
the composed one, so it goes through the component's render like the
program itself.

The probe creates the scratch network, as the stack creates the
overlay's, and exports its id as `network_id`, which the stand-ins join by.
While it stands it carries the component's name and description, the
production network's own, which is why the teardown's last reading is by
id.

From the root of the checkout that holds `.credentials/`:

```sh
PROBE=$PWD/.claude/overlay-probe
PULUMI=$(mise which pulumi)
probe() {
    (cd "$PROBE" && PULUMI_BACKEND_URL="file://$PROBE/state" PULUMI_HOME="$PROBE/home" \
        PULUMI_CONFIG_PASSPHRASE=probe "$PULUMI" "$@")
}
mise x uv -- uv sync
mkdir -p "$PROBE/state"
cat > "$PROBE/Pulumi.yaml" <<'EOF'
name: overlay-probe
runtime:
  name: python
  options:
    toolchain: uv
    virtualenv: ../../.venv
EOF
cat > "$PROBE/__main__.py" <<'EOF'
import re
from collections.abc import Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network

import pulumi

from kluster import conventions
from kluster.components.overlay import Overlay
from kluster.components.overlay.flow_rules import FlowRules, flow_rules

NAME = 'kluster-probe'
overlay = conventions.overlay
Role = overlay.Role
config = pulumi.Config()

# Production's addresses with one octet moved (physical/gateway.md §2.4.1).
SUBNET = IPv4Network('10.145.0.0/16')
LAN = IPv4Network('10.1.5.0/24')
GATEWAY = IPv4Address('10.145.1.1')
HOMELAB = IPv4Address('10.145.180.10')
RESOLVERS = (IPv4Address('10.1.5.3'), IPv4Address('10.1.5.4'))

# Every identity is minted in the probe's state, as the stack mints the CI ones.
ROSTER = (
    overlay.GeneratedMember(name='gateway', address=GATEWAY, role=Role.INFRA),
    overlay.GeneratedMember(name='homelab', address=HOMELAB, role=Role.INFRA),
    overlay.GeneratedMember(name=overlay.MEMBER_CI_PHYSICAL, address=IPv4Address('10.145.2.1'), role=Role.CI),
    overlay.GeneratedMember(
        name=overlay.MEMBER_CI_DNS,
        address=IPv4Address('10.145.2.2'),
        role=Role[config.get('ciDnsRole', 'ci').upper()],
    ),
    overlay.GeneratedMember(name='personal-a', address=IPv4Address('10.145.0.101'), role=Role.PERSONAL),
    overlay.GeneratedMember(name='personal-b', address=IPv4Address('10.145.0.102'), role=Role.PERSONAL),
)


@dataclass(frozen=True)
class Control:
    """The composed program with the lines one control names replaced."""

    program: FlowRules
    kind: str

    @property
    def members(self) -> tuple[str, ...]:
        return self.program.members

    def render(self, node_ids: Mapping[str, str]) -> str:
        nodes = '|'.join(node_ids.values())
        pattern, replacement = {
            # The closing node-address drops, keyed on the tag instead.
            'tags': (rf'(?:^drop zt(?:src|dest) (?:{nodes});\n)+', 'drop tseq role ci;\ndrop treq role ci;\n'),
            # The ARP node-address drops, gone.
            'arp': (rf'(?:^drop ethertype arp and zt(?:src|dest) (?:{nodes});\n)+', ''),
        }[self.kind]
        text, blocks = re.subn(pattern, replacement, self.program.render(node_ids), flags=re.MULTILINE)
        if blocks != 1:
            raise ValueError(f'control {self.kind} matched {blocks} blocks of the program, not one')
        return text


rules = flow_rules(gateway_overlay_address=GATEWAY, homelab_overlay_address=HOMELAB, resolver_site_addresses=RESOLVERS)
control = config.get('control')
network = Overlay(
    NAME,
    flow_rules=rules if control is None else Control(rules, control),
    roster=ROSTER,
    managed_routes=(overlay.ManagedRoute(SUBNET, None), overlay.ManagedRoute(LAN, GATEWAY)),
    dns=overlay.ManagedDns(domain='probe.invalid', servers=RESOLVERS),
)
for member, identity in network.identities.items():
    pulumi.export(member, pulumi.Output.secret(identity.private_key))
pulumi.export('network_id', network.network.network_id)
EOF
probe stack ls --all       # an empty table: the backend in hand is the probe's own
probe stack init probe
mise x uv -- uv run ci-stack physical config get zerotierApiToken | probe config set --secret zerotierApiToken
```

The token is read out of `physical`'s configuration under that stack's
own passphrase, and it is the probe's one credential. The rest runs one
line at a time, each reading the result of the one before:

```sh
probe preview --diff       # a `+` on everything the program declares
probe up
probe preview --refresh --expect-no-changes
```

The first preview plans the stack, the component and its provider, an
identity and a member per stand-in, and the network, whose `flowRules`
is yet to be known, since the identities it names are minted by the same
run. The refreshed preview exits zero: Central holds what the program
declares, so a `via` it normalized is fixed in the program before the
stack makes a network of its own. A `~` on the network whose only field
is `dns` is the provider's, as §2.7 says: `probe up --refresh` writes the
block, and the refreshed preview is taken again.

**The stand-ins** are rootless containers on the workstation:

| Stands for | Stand-in | Address | Role | In its namespace |
| --- | --- | --- | --- | --- |
| the device | `gateway` | `10.145.1.1`, and `10.1.5.1` on the stand-in LAN | `infra` | forwarding on; a listener on 22 and one on 443, each answering with a banner naming it |
| the homelab host | `homelab` | `10.145.180.10` | `infra` | a listener on 22 |
| the `physical` identity | `ci-physical` | `10.145.2.1` | `ci` | a listener on 22 that no member may reach |
| the `dns` identity | `ci-dns` | `10.145.2.2` | `ci`, or `personal` under `ciDnsRole` | client tools |
| a personal device | `personal-a` | `10.145.0.101` | `personal` | a listener on 22; an mDNS responder; `10.145.1.1` as a second address, for item 8 |
| a personal device | `personal-b` | `10.145.0.102` | `personal` | client tools |
| alice, bob, and a LAN host no leg names | the resolver stand-in, not a member | `10.1.5.3`, `10.1.5.4`, `10.1.5.50` | none | a listener on 80 at each address; a route to `10.145.0.0/16` via `10.1.5.1` |

The procedure holds each of these, for the reason given:

-   **Every member stand-in runs the device's image by its pin, with the
    two grants the device's machine has**: the tunnel device and
    `CAP_NET_ADMIN` (`components/gateway/container.py`). The pin is the
    device's own build, for its architecture, so on a workstation of
    another one it runs under `qemu-user` emulation, and that is a
    precondition: `/proc/sys/fs/binfmt_misc/qemu-aarch64` is registered,
    and its first line reads `enabled`. Emulation changes the daemons'
    timing, which no confinement reading depends on; item 4 is a race,
    so its reading here is indicative, and gateway-cutover.md §8.3's is
    its record. Each stand-in takes its identity as the CI action
    installs one, `identity.secret` in the state directory
    before the daemon starts, and takes `networks.d/<scratch id>.conf`,
    since the daemon joins at start exactly the networks that directory
    names (`OverlayDaemon` in `components/gateway/container.py`). Its
    client tools and listeners run in a second container of the same
    image that shares its network namespace and adds `CAP_NET_RAW`, so
    the daemon's own container carries the device's grants and no more.
-   **The CI end runs the release the action pins.** The image builds
    the release the action installs, but it is pinned by digest, so
    before any reading `zerotier-cli -v` in a stand-in is compared with
    the action's `ZEROTIER_VERSION`. Where they differ, the CI stand-ins
    run ZeroTier's own packaging of the action's release instead.
-   **The stand-in LAN is reachable only through the gateway stand-in.**
    Only the gateway and resolver stand-ins join it, it is internal, and
    each CI and personal stand-in's `ip route get 10.1.5.3` names its
    ZeroTier interface. Any other path would carry a CI stand-in's call
    past the rules under test, and its positive readings would pass for
    the wrong reason.
-   **Every scratch address is private in ZeroTier's scope.** A client
    installs a global-scope managed address or route only under
    `allowGlobal`, which is off by default, and `10.0.0.0/8` is private.
    The ranges are also disjoint from every network this program
    declares, which `tests/test_overlay_probe.py` holds.
-   **Nothing outlives the drill.** Every container carries a fixed
    `kluster-probe-` name and a PID limit, since the image runs s6; they
    are removed by name with their volumes, and the stand-in LAN with
    them, so the drill is idempotent and safe to repeat.

In the same shell, once `probe up` has passed:

```sh
IMAGE=$(sed -n 's/^ *versions:image-gateway-zerotier: \(.*\):[^:@/]*\(@sha256:[0-9a-f]*\)$/\1\2/p' versions/physical.yaml)
NETWORK=$(probe stack output network_id)
on() { m=$1; shift; podman exec "kluster-probe-$m-tools" "$@"; }   # a command in a stand-in's namespace
zt() { on "$1" ip -o -4 addr show to 10.145.0.0/16 | awk '{print $2; exit}'; }   # its ZeroTier interface, once
serve() { podman exec -d "kluster-probe-$1-tools" nc -lk -p "$2" -e echo "kluster-probe-$1:$2"; }
ready() { until on "$1" which avahi-daemon >/dev/null; do sleep 2; done; }   # its tools are installed
standin() {   # standin <member> [podman run options…]
    m=$1; shift
    mkdir -p "$PROBE/standins/$m/networks.d"
    : > "$PROBE/standins/$m/networks.d/$NETWORK.conf"
    (umask 077; probe stack output "$m" --show-secrets > "$PROBE/standins/$m/identity.secret")
    podman run -d --rm --name "kluster-probe-$m" --pids-limit 256 \
        --device /dev/net/tun --cap-add NET_ADMIN \
        -v "$PROBE/standins/$m:/var/lib/zerotier-one" "$@" "$IMAGE"
    podman run -d --rm --name "kluster-probe-$m-tools" --hostname "$m" --pids-limit 256 \
        --network "container:kluster-probe-$m" --cap-add NET_ADMIN,NET_RAW --entrypoint sh "$IMAGE" \
        -c 'apk add -q --no-cache tcpdump iproute2 dbus avahi avahi-tools && exec sleep infinity'
}

podman network create --internal --disable-dns --subnet 10.1.5.0/24 --gateway 10.1.5.254 kluster-probe-lan
podman run -d --rm --name kluster-probe-resolver --pids-limit 256 --cap-add NET_ADMIN \
    --network kluster-probe-lan:ip=10.1.5.3 --entrypoint sh "$IMAGE" -c '
        ip addr add 10.1.5.4/24 dev eth0 && ip addr add 10.1.5.50/24 dev eth0 &&
        ip route add 10.145.0.0/16 via 10.1.5.1 && exec nc -lk -p 80 -e echo kluster-probe-resolver:80'
standin gateway --network podman --network kluster-probe-lan:ip=10.1.5.1 --sysctl net.ipv4.ip_forward=1
standin homelab
standin personal-a
standin personal-b
```

`--disable-dns` keeps the internal network's own resolver out of the
gateway stand-in's `resolv.conf`, where it would answer for nothing
outside and leave `apk` unable to reach its mirror.

**The first readings are the drill's own preconditions.** Each stand-in
started so far reports `ONLINE` in `zerotier-cli info`, run in its
daemon's container with `podman exec kluster-probe-<m>`, and
`zerotier-cli -v` there prints the action's `ZEROTIER_VERSION`. Then,
once each tools container has its packages, the listeners and the mDNS
responders:

```sh
for m in gateway homelab personal-a personal-b; do ready "$m"; done
serve gateway 22; serve gateway 443; serve homelab 22; serve personal-a 22
for m in personal-a personal-b; do
    on "$m" sh -c "mkdir -p /run/dbus && dbus-daemon --system --fork &&
        sed -i 's/^#*allow-interfaces=.*/allow-interfaces=$(zt "$m")/' /etc/avahi/avahi-daemon.conf &&
        avahi-daemon -D --no-drop-root --no-chroot"
done
```

**Item 4** is read as the CI stand-ins start, because it is about a first
dial: each one's first connection, issued once its interface holds its
address, is to its own first target, and it connects. The dial is a
single connect with no retry of its own beyond the kernel's, as the
device-files provider's is:

```sh
standin ci-physical; serve ci-physical 22
until on ci-physical ip -4 addr show to 10.145.2.1/32 | grep -q inet; do sleep 1; done
on ci-physical nc -w 30 10.145.1.1 22       # kluster-probe-gateway:22
standin ci-dns
until on ci-dns ip -4 addr show to 10.145.2.2/32 | grep -q inet; do sleep 1; done
on ci-dns nc -w 30 10.1.5.3 80              # kluster-probe-resolver:80
ready ci-physical; ready ci-dns
for m in ci-physical ci-dns personal-a personal-b; do on "$m" ip route get 10.1.5.3; done   # each: dev zt…
```

**Items 1, 2 and 5 are one matrix.** A connection that completes and
returns the listener's banner proves both legs, and a dropped flow
shows as a timeout, which the loop prints as `dropped`:

```sh
for from in ci-physical ci-dns personal-b; do
    for to in 10.145.1.1:22 10.145.1.1:443 10.145.180.10:22 10.1.5.3:80 10.1.5.4:80 10.1.5.50:80 \
              10.145.0.101:22 10.145.2.1:22; do
        [ "$from:$to" = ci-physical:10.145.2.1:22 ] && continue   # its own address: read below
        printf '%s -> %s: ' "$from" "$to"
        on "$from" nc -w 5 "${to%:*}" "${to#*:}" || echo dropped
    done
    for to in 10.145.1.1 10.145.180.10 10.1.5.3 10.1.5.4 10.1.5.50 10.145.0.101 10.145.2.1; do
        [ "$from:$to" = ci-physical:10.145.2.1 ] && continue      # its own address replies locally
        printf '%s ping %s: ' "$from" "$to"
        on "$from" ping -q -c 2 -W 2 "$to" >/dev/null && echo replies || echo dropped
    done
done
on ci-physical nc -w 5 10.145.2.1 22        # the CI listener answers inside its own namespace
```

| Destination | From `ci-physical` | From `ci-dns` | From `personal-b` |
| --- | --- | --- | --- |
| gateway shell, `10.145.1.1:22` | connects | dropped | connects |
| gateway controller door, `10.145.1.1:443` | connects | dropped | connects |
| homelab shell, `10.145.180.10:22` | connects | dropped | connects |
| resolvers, `10.1.5.3:80` and `10.1.5.4:80` | dropped | connects | connects |
| the LAN host no leg names, `10.1.5.50:80` | dropped | dropped | connects |
| a personal member, `10.145.0.101:22` | dropped | dropped | connects |
| the CI listener, `10.145.2.1:22` | not read | dropped | dropped |
| `ping -c 2 -W 2` to any of the above | dropped, its own address not read | dropped | replies, except from a CI stand-in |

**Every "dropped" is paired with a member that connects to the same
address and port**, so a drop reads as the rules and not as a dead
listener. The CI listener, which no member may reach, is the one
exception, and is shown listening from inside its own namespace
instead.

Beside the matrix:

-   **Item 3.** A capture on `ci-dns`'s ZeroTier interface during its
    resolver call shows the gateway stand-in's MAC as the frame's
    destination and `10.1.5.3` as its IP destination: the pre-forward
    destination the leg matches.

    ```sh
    on ci-dns sh -c 'tcpdump -leni "$1" -c 1 "tcp dst port 80" 2>/tmp/capture & \
        until grep -q listening /tmp/capture; do sleep 0.1; done; nc -w 5 10.1.5.3 80; wait' - "$(zt ci-dns)"
    on gateway ip -o link show "$(zt gateway)"  # the MAC the capture's destination names
    ```

-   **Item 5.** A link-local IPv6 ping between the personal stand-ins
    replies. A stand-in with no `fe80::` address on its ZeroTier
    interface has no IPv6 in its namespace, and this half is then
    unreadable rather than passed.

    ```sh
    LL=$(on personal-a ip -6 -o addr show dev "$(zt personal-a)" scope link | awk '{print $4}' | cut -d/ -f1)
    on personal-b ping -c 2 "$LL%$(zt personal-b)"
    ```

-   **Item 6.** `on personal-b avahi-resolve -4 -n personal-a.local`
    prints `10.145.0.101`, and `avahi-resolve -6 -n personal-a.local`
    prints personal-a's link-local address: the responder is held to its
    ZeroTier interface, so both answers crossed the overlay. Item 5's
    ping is what exercises IPv6 framing there.
-   **Item 8, third part.** `personal-a` takes `10.145.1.1` as a second
    address, so its kernel answers ARP for it, and a run's ARP for the
    gateway meets two answers unless the program drops one. The
    `arping` shows only the gateway stand-in's MAC, and the shell's
    banner still names the gateway rather than `personal-a`, whose
    listener answers on the same port. Under `control=arp` (below),
    with the second address taken again, the same `arping` shows both
    MAC addresses, which is what makes the reading able to fail. The
    second address goes once each reading is in, since it would answer
    `personal-b`'s matrix calls to the gateway too.

    ```sh
    on personal-a ip addr add 10.145.1.1/16 dev "$(zt personal-a)"
    on ci-physical ip neigh flush dev "$(zt ci-physical)"
    on ci-physical arping -c 3 -I "$(zt ci-physical)" 10.145.1.1
    on ci-physical nc -w 5 10.145.1.1 22        # kluster-probe-gateway:22
    on personal-a ip addr del 10.145.1.1/16 dev "$(zt personal-a)"
    ```
-   **Item 9.** The matrix already shows `ci-dns`'s shells timing out
    and its resolvers connecting. The control comes first: with
    `ciDnsRole=personal` and `control=tags`, `ci-dns` opens
    `10.145.1.1:22`, which is what makes the reading able to fail and
    shows that the new tag has reached it. With `control` removed and
    the tag still `personal`, the shell is dropped again, and the
    resolvers still connect: the confined reading, under a tag known to say
    `personal`. The composed program names no tag, so read without the
    control first the same cell would not tell the two tags apart.

The controls run one at a time, each read and then undone:

```sh
probe config set control arp && probe up        # item 8, with the second address: both MAC addresses answer
probe config rm control && probe up             # restored: only the gateway's
probe config set ciDnsRole personal && probe config set control tags && probe up
on ci-dns nc -w 5 10.145.1.1 22                 # item 9's control: kluster-probe-gateway:22
probe config rm control && probe up
on ci-dns nc -w 5 10.145.1.1 22 || echo dropped # item 9, tagged personal: dropped
on ci-dns nc -w 5 10.1.5.3 80                   # and its resolver still connects
probe config rm ciDnsRole && probe up
```

**Teardown** removes every stand-in by name, then the network at
Central, then the directory:

```sh
for m in gateway homelab ci-physical ci-dns personal-a personal-b; do
    podman rm --force --volumes "kluster-probe-$m-tools" "kluster-probe-$m"
done
podman rm --force --volumes kluster-probe-resolver
podman network rm kluster-probe-lan
podman ps -a --filter name=kluster-probe    # nothing
if ! exported=$(mise x uv -- uv run ci-stack physical stack output --json) ||
    ! PRODUCTION=$(mise x -- jq -r '.overlay_network_id // ""' <<<"$exported"); then
    echo 'the outputs of physical did not read: stop'
elif ! state=$(probe stack export); then
    echo 'the probe state did not read: stop'
elif [ -n "$PRODUCTION" ] && grep -qi "$PRODUCTION" <<<"$state"; then
    echo 'the probe state holds the production network: stop'
else
    probe state unprotect --all && probe destroy --remove && rm -rf "$PROBE"
fi
```

**The production network is out of the probe's reach.** Every run writes
to the network it created and takes over none that exists. The teardown
reads it once more: it lifts no protection and destroys nothing while the
probe's state names the id `physical` exports, because `destroy` deletes
whatever network the state holds, and a deleted production network is a
new id every member re-joins by hand. Outputs or a state that did not read
stop it too. Outputs that read and hold no `overlay_network_id` are those
of a stack that has made no network, so there is none for the probe's
state to hold, and the teardown goes on. `rm -rf` runs only once
`destroy` has succeeded or its leftovers are gone by hand in Central.

`destroy` deletes the scratch network at Central, the component having
created it, and its members with it. Its last reading is Central's
network list: no network but the one `$PRODUCTION` names, or, where it
names none, no network named for the cluster. The directory goes in every
case, since its configuration and state hold the Central token under a
passphrase anyone can read above.

**The drill ran on 2026-11-05**, against scratch network
`8286ac0e4782e48f`, which was made by hand and adopted by the probe, from
the homelab host
([Aetf/kluster-ops#75](https://github.com/Aetf/kluster-ops/issues/75#issuecomment-6651864907)).
The probe project planned and applied, and its refreshed preview then
read `16 unchanged`. Every stand-in reported `ONLINE` on 1.16.2, the
action's `ZEROTIER_VERSION`. Items 1, 2 and 5 matched in every cell but
the homelab stand-in's column, and items 3, 6 and 9 and item 8's third
part passed. Item 4 is indicative only under emulation, where
`ci-physical`'s first dial connected and `ci-dns`'s connected on its
retry; gateway-cutover.md §8.3 is its record.

**The stand-in form's known limit is that host's own stand-in.** On
the homelab host, the homelab stand-in joins (`OK`, its address
assigned) and its interface receives nothing: its tap sent frames and
received none, no peer listed it, and nothing reached it, `personal-b`
included, which the program accepts in full. That is a fault of the
stand-in on that host and not of the program; it held across a rebuild
and a move to podman's bridge network. So that column is read in
production instead: `ci-physical`'s leg to the homelab host's SSH by
gateway-cutover.md §8.3's drift run, with the real identity. `ci-dns`
toward the homelab host has no leg in the program, so it meets the
closing drop that every other cell's drop met, and it has no reading of
its own.

#### 2.4.2 The device's half: the real gateway, after step 4

It runs after the ceremony's last step and before
[gateway-cutover.md](gateway-cutover.md) §8.2. Step 3 of the ceremony
reads one of the same things early, a door at the overlay address,
before any other device joins (§2.5); that reading does not
discharge this one, and the routed path, the ARP attribution and the
controller door below are read here alone. The reader is an overlay
member that is **not** a CI identity and not the homelab host, and
whose route to the two resolvers goes through the gateway, the route a
`dns` join installs (§2.2): `Aetf-Arch-VPS`, which is off the LAN, with
the two host routes added by hand for the reading and removed after it,
as root:

```sh
zt=$(ip -4 -o addr show | awk '$4 ~ /^10\.144\./ {print $2}')
for r in 10.0.5.3 10.0.5.4; do ip route add "$r/32" via 10.144.1.1 dev "$zt"; done
ip route get 10.0.5.3                    # names the ZeroTier interface
# ... the readings below ...
for r in 10.0.5.3 10.0.5.4; do ip route del "$r/32" via 10.144.1.1 dev "$zt"; done
```

A CI identity would add nothing here. What only the device can show is
the address its kernel sends ARP from, its doors answering at its overlay
address, and the routed path, and any member shows those; confinement
is decided in the daemons, and the device's daemon is the gateway
stand-in's binary, so a confined peer would read nothing §2.4.1 did
not. And a CI identity outside its Environment is a second live copy of
it, in scope because it can leak
([threat-model.md](../threat-model.md) §2.9), and the flap rule of §2.6
would make its safety an ordering nothing enforces: the copy dead before
CI's first join.

-   `nc -w 5 10.144.1.1 22 </dev/null` prints the device's `SSH-2.0-`
    banner, and `nc -w 5 10.144.180.10 22 </dev/null` prints the homelab
    host's.
-   `curl --noproxy '*' -sk -o /dev/null -w '%{http_code}\n' https://10.144.1.1/`
    prints a status: the controller answers at its overlay address over
    a handshake that verifies nothing, the connection
    `controller_provider` builds (item 8, first part). The provider's
    own first call through that construction is the pre-window probe of
    gateway-cutover.md §3.
-   On the device: find its ZeroTier interface by `10.144.1.1`, run
    `ip neigh del <reader> dev <it>`, then
    `tcpdump -ni <it> 'arp and host <reader>'`. Meanwhile, the reader's
    `curl --noproxy '*' -s -o /dev/null -w '%{http_code}\n'` to `http://10.0.5.3/`
    and to `http://10.0.5.4/` each prints a status, and every ARP
    request in the capture reads `who-has <reader> tell 10.144.1.1`
    (item 8, second part). The capture is on the device because the
    kernel writes the frame to the tap before ZeroTier's outbound
    filter sees it, so a request naming one of the device's LAN
    addresses shows here if one is sent.

Any other sender address in the capture is the failure item 8 names: a
run would drop the device's ARP, and `ci-dns`'s calls would fail. It is
fixed on the device before the identity sync.

### 2.5 First bring-up

Steady state is circular: the gateway is reached over the overlay, and
the ZeroTier daemon on the gateway is a container service that same
channel delivers. The gateway's overlay identity is circular in the same way — a node
id is minted by the daemon's first run on a device, so it does not exist
to be authorized until the delivery has happened.

What breaks the cycle is the LAN, which reaches the UDM before and
independently of the overlay, and an optional key of the `physical` stack:

**`gatewayBootstrapHost`** — a LAN address for the gateway, **spelled
as a literal address and never as a name**: `10.0.5.1`, the device's
own leg on the container VLAN (`conventions.site.CONTAINER_VLAN`), or
whichever other of its legs the workstation reaches. It answers one
question: where does the device answer today. While it is set, both
providers that reach the device dial that address instead of the
roster's `10.144.1.1` — the desired-state push over SSH and the
controller's API over HTTPS, one box behind two ports. Unset, which is
the steady state, both derive the address from `conventions`. Whether
the gateway is a member is a separate question with a separate
answer: the roster's entry for it, which step 2 records (§2.1).

**A name cannot be used here, and that is structural rather than a
preference.** The one apply this knob exists for runs inside the
cutover window, and that window stops both home resolvers for its whole
length — every lease on the LAN names them, so for that span nothing on
the LAN answers for any name at all
([gateway-cutover.md](gateway-cutover.md) §4). A literal address needs
no resolver; a name that the resolvers answer for is unresolvable at
the only moment this key is read. Which of the device's legs to use is
a site fact rather than one this program declares — the untagged LAN
carries no gateway address in `conventions` — so the value is confirmed
by reaching it before the window rather than derived here
(gateway-cutover.md §3).

The ceremony is four steps. Step 1 makes the overlay network and then
delivers the gateway; step 2 records the gateway's entry; step 3 makes the
members and whatever of the stack is still to apply; step 4 applies over
the overlay. **The program creates the network, and Central gives it its
id**, which is read from the stack once a run has made it
(`overlay_network_id`).

1.  **Set `gatewayBootstrapHost`, make the network, and then push the
    gateway.**

    **The network is made first, by a run that targets it with what it
    depends on.** The gateway's daemon is told which network to join by a
    file named for the network's id, out of
    `conventions.overlay.NETWORK_ID` (§1), so the id has to exist before
    the gateway's files are pushed:

    ```sh
    mise x uv -- uv run ci-stack physical up \
        -t 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay::kluster' \
        -t 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/identity:Identity::*' \
        -t 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/network:Network::kluster-network'
    ```

    The first target is the network's parent, and the second is every CI
    identity, over whose node addresses the network's flow rules are
    rendered (§2.3). The engine refuses a target that depends on a
    resource outside the targets (framework/pulumi.md §1.4), and the
    overlay's provider is targeted implicitly. The preview plans a `+` on
    the component, on each `zerotier:index:Identity` and on
    `zerotier:index:Network kluster-network`, and no other row but the
    stack's and the providers' (`tests/test_targeted_run_engine.py`).
    An identity's create generates a key pair on the workstation and
    calls Central for nothing, and the identity is live only where a
    daemon holds its secret (§2.6). The network's create sends the whole
    declaration: its routes, its rules, its pools, its DNS block and
    every IPv6 scheme off (§2.2, §2.7). The rules go in a request of their
    own after the network's, so an `up` that failed at the network may have
    left one at Central that no state holds: Central's network list is read
    before the run is made again.

    After the `up`, in this order:

    -   The MTU is set at Central, by §2.8's request.
    -   The same targets, previewed with `--refresh`, plan nothing:
        Central holds what the program declares. A `~` whose only field
        is `dns` is §2.7's.
    -   `mise x uv -- uv run ci-stack physical stack output overlay_network_id`
        prints the id, and a commit records it as
        `conventions.overlay.NETWORK_ID`. The gateway's push waits until
        the checkout that holds `.credentials/` is at that commit.

    **Then the gateway is pushed**, over the LAN, which delivers the
    services, the ZeroTier container included, and the daemon asks to
    join the network at its first start. A device that already runs
    another layout is pushed inside a cutover window that moves the live
    state under the declared paths — the procedure, its verification and
    its rollback are [gateway-cutover.md](gateway-cutover.md).
    **This is also the first apply of the whole stack, and the window
    runs only the gateway's share of it**: the cutover targets the
    gateway's own resources by URN, none of the overlay's among them
    (gateway-cutover.md §4 step 3). Why it is split that way is below.
    The rest of the stack is step 3's run. At the window of record the
    network was older than the ceremony and the homelab host was on it,
    so that part was applied ahead of step 3, with the members excluded
    (gateway-cutover.md §5 step 5).

    **Before the rest of the stack is applied, the `physical` key's
    policy carries its tenancy grants.** That run creates the guardrails in the
    root compartment, which the compartment grant alone does not reach
    (credentials.md §3). A `kluster-physical` policy minted before
    `manage quota` and `manage usage-budgets in tenancy` were part of it
    is brought up to date by running
    `mise x uv -- uv run credentials derived oci-physical mint` again,
    which also rotates the key into `Pulumi.physical.yaml`, committed as
    step 7 commits it.
2.  **Record the gateway's entry.** Read the minted node id off the
    device — `zerotier-cli info` in that container's mount namespace,
    entered as §1.6 enters it, which is the reading gateway-cutover.md §5
    takes: `nsenter --target "$(machinectl show --property=Leader --value
    zerotier)" --mount -- /usr/sbin/zerotier-cli info` — and give that id
    to the gateway's entry in `conventions.overlay.ROSTER`, at
    `10.144.1.1`. It is a commit rather than a configuration change: a
    node id is an identity the device minted once and keeps.

    **On a replacement device (§3) the network and its members are in
    state already**, and the new id is a replaced member. Once the entry
    is on `main` and the checkout that holds `.credentials/` is at it,
    one run replaces the gateway's member and nothing else:

    ```sh
    URN='urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/member:Member::kluster-member-udm'
    mise x uv -- uv run ci-stack physical preview -t "$URN"
    mise x uv -- uv run ci-stack physical up -t "$URN"
    ```

    The member's dependencies are the network, the `Overlay` component
    and the overlay's provider, and a resource outside the targets that
    state already records is stepped over with the outputs state holds
    (framework/pulumi.md §1.4). So the member is made on the network's
    id and the network is not updated: no route, rule, DNS block or pool
    reaches Central (`tests/test_targeted_run_engine.py`). The preview
    plans one replacement, on `zerotier:index:Member kluster-member-udm`,
    and no other row but unchanged ones. **Stop** on a row for anything
    else, or on any error, the refusal `… depends on … which was was not
    specified in --target list` and `Target '…' could not be found in
    the stack` among them. Then the gateway is read answering, as step 3
    reads it.
3.  **Make the members, knob still set.** The run with no targets
    creates every member, and whatever else of the stack is still to
    apply:

    ```sh
    mise x uv -- uv run ci-stack physical preview
    mise x uv -- uv run ci-stack physical up
    ```

    The preview plans a `+` for each roster entry, the gateway's
    included, and **no row on `zerotier:index:Network kluster-network`**.
    A `+` there means that step 1's network is not in this state, and a
    `+-` is a network under a new id; the run is not made on either. A
    member is a create even where Central already holds a record of the
    device asking to join, because the provider writes it onto its node
    id.

    **The order that is kept is the order of the joins.** No device has
    joined a network that did not exist before step 1, so its default
    route and its flow rules arrive with no member to mislead. The
    gateway joins first, since the default route goes via its address
    and the rules confine the CI identities to it. It is read answering
    before any other device joins, and before a CI identity is synced. On
    the device, over the LAN:

    ```sh
    leader=$(machinectl show --property=Leader --value zerotier)
    nsenter --target "$leader" --mount -- /usr/sbin/zerotier-cli listnetworks   # OK, 10.144.1.1/16
    ```

    The daemon is admitted at its next configuration request, so an
    `ACCESS_DENIED` is read again for a few minutes before it is a
    finding; one that persists is read against `zerotier-cli info`,
    whose node id is the entry's or the entry is wrong. The homelab host
    joins next, and from it `nc -w 5 10.144.1.1 22 </dev/null` prints the
    device's `SSH-2.0-` banner. **Stop** on a missing banner: the
    gateway's member is a finding to close before another device joins.

    **The worker VM waits for the homelab host.** Its libvirt session
    dials the host at its overlay address, so on a network just made the
    run fails there until the host has joined and answers, and the same
    command is then run again.
4.  **Unset the knob and apply once more.** Every client is back on the
    overlay address, so this run dials over the overlay — which is the
    verification rather than a formality: it rewrites the services through
    the path that is now load-bearing, and it converges only if that
    path carries the whole of it.

What follows the ceremony and is not the gateway's — the bring-up
verifications that need no network plugin, the `dns` stack's first
`up`, CI's identities and the zones' DS records — is
gateway-cutover.md §8.

**What `protect` holds, and what it does not.** The network is declared
with `protect=True`, because a replaced network is a new id that every
member has to join by hand, a move with a playbook of its own (§3, "The
overlay moves to another network"). A replace the provider asks for is
refused where the network is planned, ahead of every member's step, so
nothing of the overlay is written (`unable to replace resource … as it is
currently marked for protection`). A delete is refused at the network's own step,
which the engine reaches after its dependents': a `destroy` of the stack, a
run with the declaration removed, and a run with the network declared under
another resource name each delete every member at Central first, the last
creating a second network and the members on it as well, and only then
refuse (`cannot be deleted because it is protected`). `protect` keeps the
network and not its members. The preview of each of these runs fails with
that refusal, so **no `physical` run is made past a failed preview**, and a
plan that shows a `-` on the members, or a second `+` on a
`zerotier:index:Network` beside `+-` on them, is not approved.

**A plan that updates the network is read for its routes.** The diff is
printed as a list and pairs rows by position, so what is read is the set
of targets and next hops, not the row count. A `-` on the `10.144.0.0/16`
route stops the run: every member would lose its address at its next
configuration refresh. A run that wrote it anyway is repaired at Central
by hand from the workstation's own uplink, by setting the route table back
to that one route, from the root of the checkout that holds
`.credentials/`:

```sh
N=$(mise x uv -- uv run ci-stack physical stack output overlay_network_id) && [ -n "$N" ] &&
{ printf 'Authorization: token '; mise x uv -- uv run ci-stack physical config get zerotierApiToken; } |
    curl -sS -X POST -H @- -H 'Content-Type: application/json' \
        -d '{"config":{"routes":[{"target":"10.144.0.0/16"}]}}' \
        "https://api.zerotier.com/api/v1/network/$N" |
    mise x -- jq -c .config.routes                 # [{"target":"10.144.0.0/16","via":null}]
```

The same request takes the default route off
(gateway-cutover.md §5 step 5), and until its cause is fixed every
`physical` run is made in that step's first form, the network excluded,
since a run with no targets writes the route back.

**Why the window carries only the gateway's share.** This is the first
apply of the whole stack, so the rest of it is also the first
cloud network and image import, the load balancer, the A1 launches,
the Talos bootstrap and the health gate that releases the kubeconfig,
the worker VM under libvirt and the backup bucket — an inventory that belongs to
declarative/physical.md §6 and to the stack program, recalled here
only to say what the window is spared. None of it has anything to do
with the LAN's DNS, and the A1 launches carry a risk this program
cannot retry away: capacity for that shape is drawn per availability
domain, a launch that finds none in its own fails, and the component
that makes them retries nothing (`stacks/physical.py` `_placements`,
cluster/nodes.md §5). Those launches would otherwise sit in the same
update as the tens of minutes of container pulling the window is made
of, and a red `pulumi up` says the update failed rather than which
half of it converged.

**Why the network is made ahead of the gateway, and its members after
it.** The gateway's files carry the network's id, and the gateway's
member carries the node id that the daemon mints once those files have
started it, so each waits for the other's half. On a replacement device
the member is replaced by a run of its own, so that a node id that is not
the one the device holds is found by reading the device, with nothing
else written to repair around it (gateway-cutover.md §6).

**The gateway converges independently, which is what makes the split
safe.** `Gateway` is built from configuration and `conventions` alone
and nothing downstream reads a handle to it, so no resource of it
waits on anything the rest of the stack creates.

**What targeting does not remove.** The stack program still runs
whole. The account's availability and fault domains are read off the
cloud API before the gateway is declared at all, so an account this
workstation cannot reach — or a credential that has lapsed — fails the
apply inside the window having created no gateway resource, and every
provider is still configured. What targeting removes is the creation of
everything outside the gateway.

Two properties make the ceremony safe to repeat. The pinned host key is
a bare `ssh-ed25519 <blob>` line with no host name in front of it, so it
matches the device at either address and nothing is re-pinned when the
dial moves. And a moved dial address is an ordinary change rather than a
replacement (`providers/device_files/provider.py`): the file is rewritten at
the new address, and nothing is deleted at the old one — which, both addresses
being the same box, would delete what the same apply had just written.

**The ceremony is operator-local by construction.** Its first three
steps dial the LAN, and CI reaches the site over the overlay and has no path to
the LAN at all — so a first bring-up cannot be a CI run whatever the
schedule says (migration.md Phase 0), and neither can any later recovery
that starts from a gateway which is off the overlay (§3).

Two things that are *not* part of the cycle:

-   **The default route is inert** — the network carries it from the run
    that makes it, and only a device that opens the tunnel installs it
    (§2.2).
-   **CI's per-run overlay join becomes load-bearing only after §2.4.1
    and §2.4.2 pass** — until the flow rules are verified,
    `physical` runs stay operator-local. What makes it load-bearing is
    the identity sync, which pushes the two CI identities into their
    Environments: one `credentials derived sync --only` run per row,
    after step 4 and §2.4.2 (§2.4.1 having passed before the window),
    in one sitting with the `dns` stack's first `up`, with a written way
    back ([gateway-cutover.md](gateway-cutover.md) §8.3). Its reading is
    the drift check, the first run on the join it has just made
    load-bearing, and the place §2.4 items 4 and 7 are read, on the
    gateway's readiness line of the `physical` join.

There are no ordering edges between the three places the ceremony
reaches — ZeroTier Central, the device, and this program's dial to it: the
graph cannot express "authorize a member, wait for the device to join,
then dial it", because the middle step happens on the device and not in
this program. The ceremony is that ordering,
performed by the operator once.

### 2.6 CI join mechanics: two identities, serialized per stack

Facts that shape it (decided 2026-08-24):

-   **A join cannot be reused across jobs** — each hosted-runner job
    is its own VM — and folding stacks into one job to share a join
    would collapse the per-stack Environment credential partition
    (ci.md §3). Per-job joins are the shape; their recurring cost is the
    latency of each join (below).
-   **One identity live in two places flaps** (ZeroTier maps a node ID to
    one endpoint at a time), so concurrent jobs must never share an
    identity. Hence, one identity per stack — `physical` and `dns`,
    the two stacks whose jobs join — and each stack serialized by a
    **job-level `concurrency` group named after it**, `zt-physical` or
    `zt-dns`. The group has to name the identity rather than the
    workflow because the merge chain, drift and a pull request's join
    proof are different workflows joining with the same two
    identities, and a concurrency group is repository-wide. Every such
    group queues, so it delays a joining job and never cancels it.
    Which jobs join, and the queue: ci.md §2.
-   **Rejected: per-run generated identities** self-authorizing via
    the Central API — that puts the network-admin Central token into
    every environment that joins, dissolving the confinement the flow
    rules exist to provide. The legacy cluster's CI joins exactly
    this way until kluster-code retires: not part of this design, and
    the residual threat-model.md §2.9 names (§2.1).
-   **Join latency**: kluster-code's measured 1–2 min wait-for-peer is
    dominated by NAT traversal toward a NATed host member (relay first,
    then a hole-punched direct path). Here the peer is the UDM itself,
    whose ZeroTier socket (host-networking container) holds the WAN
    address un-NATed. Its WAN-local chain admits UDP to the one port the
    daemon binds, `conventions.overlay.UDM_PORT` (§4.1, §4.2 rule 7), so
    a runner's first packet toward that port is admitted, and the direct
    path needs no hole punching. ZeroTier's relays carry the traffic
    until the runner has learned that address from the roots, and
    wherever the direct path fails. §2.4 item 7 measures it, as the
    seconds on the gateway's readiness line in every job that joins with
    the `physical` identity, which waits for the gateway's shell: 9 s in
    gateway-cutover.md §8.3's drift run. A join that misses its deadline
    fails its job, as one did on 2026-11-19 (run 44657773238, the
    gateway's peer listed as `RELAY`). The same day, run 44639021122's
    dial to the homelab host timed out after its join. Each passed when
    rerun. The homelab host is a NATed member, the one a run dials for
    the libvirt session. A runner's first packets to it go by a root
    (the next item). Its daemon asks the gateway, through §4.2 rule
    8's UPnP and NAT-PMP service, for a mapping of WAN UDP
    `conventions.overlay.HOMELAB_PORT` to the same port on the host, and
    pushes the mapped address to its peers, which gives the runner a
    direct path to that port. While the mapping is lapsed (§4.2 rule 8)
    the member is relayed until hole punching succeeds, and §3's "The
    homelab member reads `RELAY`" tells which. The readings that tell
    whether each path answers its member are
    [Aetf/kluster-ops#881](https://github.com/Aetf/kluster-ops/issues/881).
-   **The gateway holds a UDP flow longer than a member waits between two
    contacts with its roots.** This is for every member inside the home:
    the homelab host, a laptop, a PC, a phone, and one that nobody has
    configured. A peer outside, a CI runner among them, first reaches
    such a member through one of ZeroTier's roots, which sends to the
    address and port it last heard the member from. The gateway lets that
    packet in only while it holds the member's own flow to the root, in
    IPv4 behind the masquerade and in IPv6 behind the WAN drop (§4.1).
    ZeroTier 1.16.2 contacts a root from all its sockets every 225 s, and
    a flow that ends sooner can leave the member out of reach, until the
    next contact, for a peer that has no path to it yet, as a fresh runner
    has none. Two members that keep a direct path need no root. So §4.2 rule 13 holds a flow for 300 s. A member with an
    older core may contact its roots every few seconds and never show the
    fault. A restart of the gateway, or a new address from the internet
    provider, ends every flow, and each member is back at its next
    contact. Whoever moves the ZeroTier release that the CI member
    installs, or the gateway's image, reads the time between two contacts
    in the new source, as the comment at `UDP_FLOW_SECONDS` has it: the
    members at home come to that release by themselves.

### 2.7 Managed DNS: the tunnel's resolver

The network carries one managed-DNS block,
`conventions.overlay.MANAGED_DNS`: the search domain `h.ucw.phd`
(`conventions.HOSTS_ZONE`, declarative/dns.md §4), matching the domain
home DHCP leases hand out so bare labels complete the same way on the
tunnel as at home, and the two home resolvers, alice and bob, at their
container-VLAN addresses (`conventions.gateway.RESOLVERS`). It is a
field of the network beside the routes and the rules, written by the
same `physical` apply with the token the overlay component already
holds; Central mints no narrower credential, and none is added. The
resolvers have no overlay address to push instead: they are containers
on the gateway, not members.

**The managed DNS block is the tunnel's resolver.** Its servers are
reached only through the tunnel or from home, and a device applies it
only while it holds the tunnel. A tunnelled device then asks the
resolvers every home client asks and gets the answers a home client
gets: the VIPs, the home-only names, filtering, and bare labels under
`h.ucw.phd`. That keeps the rule that a block is carried by the network
that carries a route to its servers: the default route is that route,
for the devices that take it (§2.2). No route of its own reaches the
resolvers, so the flow rules do not stand in the way of a personal
member, and the two CI identities, which they do confine (§2.3), are
Linux runners, on which the push is a no-op (below).

**Why the search domain is `h.ucw.phd` rather than `<primary>`.** Every
client completes a bare label with its search domain, and some never
send a bare query at all (declarative/dns.md §4). Keeping `<primary>` as
the tunnel's search domain would leave Android Chrome unable to resolve
home devices by bare label, and bare names such as `ups` or `haos` would
resolve to the service on the tunnel while resolving to the device at
home. With `h.ucw.phd` pushed instead, Android resolves every bare name
and home-only service out of the box, Linux adds `h.ucw.phd` alongside
`'~<primary>'`, and Windows uses the `.` Name Resolution Policy Table
rule below with `allowDNS` kept off. Only macOS pays a cost: its
supplemental resolver under `allowDNS` is scoped to `h.ucw.phd` alone,
so a Mac on the tunnel does not reach home-only `*.<primary>` services —
an accepted trade-off because macOS is not used away on the full tunnel.

**The push reaches every member and is inert on each until that member
opts in.** The controller hands the block to every joined device the
way it hands out the routes, and each device applies it only under its
own setting — off by default, set on the device, and neither readable
nor settable from Central. That is why opting in is a device's decision
and not a roster field (§2.1): a field would be a claim nothing
enforces.

| Member | Applies the block | If its setting is on without the tunnel |
| --- | --- | --- |
| Linux: the homelab host, the gateway, the VPS, the runners, a laptop | Never. The client implements no DNS there, and `allowDNS` changes nothing. | Does not arise. |
| macOS | Only under `allowDNS`, off by default. The client registers a supplemental resolver and search domain scoped to `h.ucw.phd` (`osdep/MacDNSHelper.mm`). | At home, it reaches alice and bob directly. Away, every `*.h.ucw.phd` name fails on that device, and nothing else does. |
| Windows | Kept off (`allowDNS=0`): ZeroTier registers a Name Resolution Policy Table rule for `h.ucw.phd` with no search suffix (`osdep/WinDNSHelper.cpp`), which neither sends `*.<primary>` names nor completes bare labels. Use the full-tunnel rule below instead. | If the `.` rule below is left on while the gateway cannot be reached, no name resolves until the off shortcut removes it. |
| Android | Only in the app's Network DNS mode. The join dialog starts in No DNS, where the VPN carries no server and resolution stays with the network the phone is on. | Away from home, every lookup fails (below). |

**On Android the block takes every query, not the domain's.** A VPN
that provides DNS servers receives every query of the apps it applies
to (AOSP `netd`, `NetworkController.cpp`), so in Network DNS mode alice
and bob answer everything while ZeroTier is connected and `h.ucw.phd` is
added as the search domain. The app adds the
pushed servers and no route for them, and adds the default route only
under Route Via ZeroTier; `netd` sends the queries to the servers,
falling through to the default network when the VPN has no route to
them. With the tunnel off, a phone away from home therefore asks
`10.0.5.3` on whatever network it is on, where nobody answers, and
every lookup fails. A phone in No DNS mode never sees the servers.

**So the resolver and the tunnel are one setting in two places on a
device, switched together.** What a person does:

| Device | Once | Per use |
| --- | --- | --- |
| Android | Joined in Network DNS mode, Route Via ZeroTier checked. | Connect, disconnect. |
| Linux | `net.ipv4.conf.all.rp_filter=2`. At home, `systemd-networkd` needs `UseDomains=yes`, so DHCP sets the search domain; `NetworkManager` needs nothing. | `zerotier-cli set <network id> allowDefault=1`, then `resolvectl dns <zt> 10.0.5.3 10.0.5.4` and `resolvectl domain <zt> h.ucw.phd '~<primary>'`. Off: `allowDefault=0` and `resolvectl revert <zt>`. |
| Windows | As administrator, `Set-DnsClientGlobalSetting -SuffixSearchList h.ucw.phd`; keep `allowDNS` off. | Run the on and off shortcuts below as administrator instead of toggling Allow Default in the tray. |
| macOS | Nothing. | `allowDefault` and `allowDNS` on together, off together (covers `*.h.ucw.phd` and bare names, not home-only `*.<primary>` services). |

**Windows away on the full tunnel.** Two administrator PowerShell
shortcuts replace Allow Default in the tray while `allowDNS` stays off:

```powershell
# on
zerotier-cli set <network id> allowDefault=1
Add-DnsClientNrptRule -Namespace '.' -NameServers 10.0.5.3,10.0.5.4 -Comment home
# off
zerotier-cli set <network id> allowDefault=0
Get-DnsClientNrptRule | Where-Object Comment -eq home | Remove-DnsClientNrptRule -Force
```

The `.` rule sends every query — ordinary names as well as home names —
to alice and bob, and Chrome hands name resolution to Windows whenever
any Name Resolution Policy Table rule is present. Left on, everything
works at home and away, and if the home cannot be reached no name
resolves until the off shortcut runs. Left off, everything works at
home; away, ordinary names, public services, and the declared hosts with
a public record (`homelab`, `gw`, `xps`) resolve while home-only services
and `haos.h.ucw.phd` do not.

On Android the hatch is the ZeroTier switch itself. The app fixes the
DNS mode in its join dialog and offers no later edit, while Route Via
ZeroTier is a checkbox on the network's page (`kaaass/ZerotierFix`,
`JoinNetworkFragment.java`, `NetworkDetailFragment.java`). A phone is
therefore either a hatch device as above or a members-only device, No
DNS with the route off, and moving between the two is a leave and a
join.

**Names under the block:**

-   On Android, Linux (with the recipe above), and Windows (with the `.`
    rule above), a home-only name resolves as it does at home, through
    the tunnel, and a split-horizon name resolves to its VIP rather than
    to its public record.
-   A bare label completes under `h.ucw.phd` on every client that sets
    that search domain — Android from the pushed block, Linux from
    `resolvectl domain`, Windows from `SuffixSearchList`, and macOS from
    `MacDNSHelper.mm` — so `go`, `nas`, `gw`, and every device's
    hostname resolve identically at home and on the tunnel. Overlay
    member names (`<label>.zt.ucw.phd`) sit under `ucw.phd` rather
    than `h.ucw.phd` and are dialed at their full name. Labels are the
    roster names as the record helper normalizes them (`s26-ultra`,
    `aetf-arch-homelab`). The resolvers answer each overlay name from a
    rule of their own, one per roster entry (declarative/dns.md §3),
    with the address the public record carries. Both are derived from
    the same entry, so the answer is the same whichever of them gives
    it, and it does not depend on the resolvers reaching upstream.
-   A client keeps at most four pushed servers and drops the rest
    silently; two are pushed, and the block is held inside the bound —
    the client's `ZT_MAX_DNS_SERVERS` — in `test_conventions`.

**The failure mode is per device.** A tunnelled device whose gateway is
unreachable has no network at all until its setting is off (§2.2), so a
scope on the block buys nothing there. A Mac that left `allowDNS` on
without the tunnel loses every `*.h.ucw.phd` name while away from home,
because the scoped resolver pre-empts the public records and does not
fall through to the device's default resolver; turning `allowDNS` off
removes it at once. A Windows machine that left the `.` rule on while
the gateway cannot be reached loses all name resolution until the off
shortcut removes the rule. A device that never opted in was never
exposed.

**A forged answer is bounded by the certificates.** The pushed servers
are home addresses, so a device that applies the block away without the
tunnel asks whatever holds those addresses on the network it is on.
Every home name is served over TLS under the zone's certificate, which
bounds what a forged answer achieves, and the combination is the
misconfiguration the table above already names.

**The create writes the block with the rest of the declaration**, at the
pinned release: a network just made holds it before any update.
`zerotier/terraform-provider-zerotier#43`, open, reports it lost on the
first apply and written by the second. That loss would show in the
refreshed preview that follows the run which makes the network (§2.5
step 1), as a `~` on `kluster-network` whose only field is `dns`, and one
more apply with the same targets would write the block. An update writes
it with the rest too, so no other plan is expected to show a `dns` diff.

### 2.8 The MTU: declared here, held at Central by hand

The overlay's MTU is **1280**, `conventions.overlay.MTU`, where
ZeroTier's default is 2800.

**A cellular path forces it.** ZeroTier splits a frame that does not fit
one of its UDP packets, and by default it fills each to a payload of
1432 bytes, 1460 with the IP and UDP headers. The path measured, from
the homelab host to a phone on a cellular network, drops a packet above
about 1440 bytes and returns no "fragmentation needed". So neither TCP
nor ZeroTier learns a smaller size: a connection opens and then stalls
on its first full segment. At 1280 a frame and ZeroTier's overhead fit
one packet that the path carries. The value goes no lower: 1280 is the
floor every member's daemon raises a smaller one to, and the least IPv6
allows a link.

**It is the network's MTU because that is the one setting that covers
both ends.** The controller hands it to every member, so it bounds what
each of them sends. The daemon's own setting, a path's `mtu` in
`local.conf`, bounds only what that one member sends, and a phone has no
`local.conf`.

**The program does not set it.** `zerotier.Network` has no argument for
the MTU at the pinned release, so the value is set at Central by hand and
the constant is its declaration: nothing in this repository reads the
constant, and nothing compares it with what Central holds. The create
sends no value for it either, so a network this program makes starts at
Central's default, 2800, and takes the request below right after the run
that makes it, before any device joins.

**How it is read.** This request reads what Central holds, from the root
of the checkout that holds `.credentials/`:

```sh
N=$(mise x uv -- uv run ci-stack physical stack output overlay_network_id)
{ printf 'Authorization: token '; mise x uv -- uv run ci-stack physical config get zerotierApiToken; } |
    curl -sS -H @- "https://api.zerotier.com/api/v1/network/$N" |
    mise x -- jq .config.mtu                       # 1280
```

`netconf=` on the `zt-reading:` line that ends every CI join
([ci.md](../framework/ci.md) §2) is what Central handed that member.

**How it is set**, from the same place:

```sh
N=$(mise x uv -- uv run ci-stack physical stack output overlay_network_id) && [ -n "$N" ] &&
{ printf 'Authorization: token '; mise x uv -- uv run ci-stack physical config get zerotierApiToken; } |
    curl -sS -X POST -H @- -H 'Content-Type: application/json' \
        -d '{"config":{"mtu":1280}}' \
        "https://api.zerotier.com/api/v1/network/$N" |
    mise x -- jq .config.mtu                       # 1280
```

A change of the value is this request and the constant, in one sitting.

**What an apply does to it.** A refresh, a preview and an `up` that
leaves the network unchanged do not touch it, because the provider
neither reads nor plans the field. An update of the network does send
it: the provider builds the whole configuration anew from its own
arguments, and the client library writes the missing MTU as
`"mtu": null`. Any change to the network's declared inputs is such an
update, a roster change that places or frees an address included, since
the pools derive from the roster (§2.1).

**Central keeps the value over that null.** An update that the provider
made of this network, its MTU set, left it at 1280, read before the
update and after it. ZeroTier's published controller stores its default,
2800, for an MTU that is no number, so what keeps the value is Central's
own handling of the null, which nothing pinned here holds. `netconf=` on
the next CI join reads it after any update. A 2800 there means that
Central keeps the value no longer, and the request that sets it then
follows every update of the network.

**The bump that adds the argument is the other way to lose it.** The
argument proposed upstream (`zerotier/terraform-provider-zerotier#73`)
defaults to 2800 and is sent on every update, so under it a network that
declares no MTU plans 2800. A bump of the provider merges with nobody
reading it (ci.md §3), so the suite stops it: `tests/test_overlay.py`
fails once `NetworkArgs` takes `mtu`.

**What is held by hand, and until when.** The layer is:

-   that case;
-   the request that sets the MTU, and what this section says of holding
    it by hand;
-   the sentence on the MTU in the comment at the network in
    `components/overlay/__init__.py`, and the clause of that module's
    docstring saying `Overlay` does not declare the MTU;
-   what the comment at `conventions.overlay.MTU` says of Central holding
    it by hand and of a change reaching no member until the request;
-   the MTU's clauses in row R7 of
    [sources-of-truth.md](../sources-of-truth.md).

It goes once the pinned `zerotier/zerotier` release takes `mtu` on
`Network`, which is what turns the case red. The change that makes the
bump declares `conventions.overlay.MTU` on the network and deletes the
layer; the constant stays.

## 3. Failure & recovery (playbook census)

Per the census discipline (state-backend.md §7): title, trigger, gist —
executable form ships with the implementation.

**Standing decision: an unreachable gateway fails the whole `physical`
preview.** Every device-files resource diffs against the device rather than
against state, so a preview asks the device about each of them; with the UDM
down, its ZeroTier container down, or the overlay itself down, all of them
fail, and the run produces no plan. That is intended — a
preview that reports "no changes" about a device it never looked at is
worse than one that says it could not look — and the cost is real: while
the gateway is unreachable, no `physical` pull request can be previewed
and no `physical` change of any kind can land, gateway-related or not.
The side-door playbooks below are what shortens that window; a bring-up
knob is what covers a gateway that is off the overlay for a reason
(§2.5).

The `dns` stack is deliberately the other way round: an unreachable
resolver fails its own resource, and the zones converge wherever their
steps had already started (framework/ci.md §2). Once a step fails the
engine starts no further one, and the resolvers are configured one
after the other, in the order `conventions.gateway.RESOLVERS` gives
them, so that no two restart their DNS listeners at once
(declarative/dns.md §3): a resolver whose configuration failed holds
the next resolver's configuration until the next run. While the first
resolver is down, a merged change to the rule list waits for it to
answer again before it reaches the second, unless
`mise x uv -- uv run ci-stack dns up --target <URN>` updates the
second resolver's `AdGuardConfiguration` alone. The two are asymmetric because the
gateway is `physical`'s own management path, so a plan made without
reaching it would describe a device the apply cannot touch either,
while a resolver is a leaf whose absence says nothing about the records
at the registrar. The `dns` join waits for the first of the two
resolvers to answer, which proves the run's own route through the
gateway (§2.2), so one resolver down fails its own resource and both
down, or the gateway, fail the job at the join.

-   **ZeroTier container down on the UDM** — trigger: physical-stack CI runs
    fail to reach the UDM; a device holding the tunnel loses its network;
    `gateway-health` reports the member neither `ONLINE` nor `TUNNELED`
    while its machine
    runs (§1.6). The
    repair tool (the device-files push) itself rides the overlay, hence
    the side-door: connect to the **homelab host's direct overlay
    address** (member-to-member traffic needs no managed routes), hop to the LAN, SSH the
    UDM, restart the machine or rerun the boot chain's two machine
    scripts (§1.1). The hop reaches the whole LAN because the host
    takes no route through the gateway (§2.2). If the host is also
    down: physical presence (LAN). For the duration, a device holding
    the tunnel has no network, and its own remedy is its setting's
    switch.
-   **Firmware update wiped the services** — trigger: post-update, the
    machines' links are gone from `/var/lib/machines`. The update is a
    step of [operations.md](../operations.md) §2.10, whose run goes on
    once this entry has answered it. The boot chain re-establishes them
    autonomously (§1.1); verify the overlay comes back (it carries the
    management path). Where the update did not carry `/etc` across —
    their settings gone from `/etc/systemd/nspawn` too — the chain did
    not start either: copy `udm-boot.service` back into place first
    (§1.2), and it restores the rest. Fallback if host-networking
    nspawn misbehaves post-update: the unifios-utilities apt pattern
    (architecture.md §5.3). An update that moved the base the program is
    written for is a finding of `gateway-health`'s next reading, "The
    device's base moved" below.
-   **UDM replaced** — trigger: hardware failure/RMA. Restore from the
    UniFi autobackup (the copies under `~/.config/gw-backups/unifi/` on
    the homelab host, which `gateway-backup-pull` keeps, §1.6), re-run the
    device-files provider for the services, and replace the node id in
    the gateway's roster entry with the one the new device mints
    (identity lives in `/data`, lost with the box); the entry, its
    address and the default route that names it stay. It is the §2.5 ceremony
    over again, bootstrap knob and all, since a replacement box is a
    device with no identity and no services; the new node id is a replaced
    member, created by step 2's targeted run. For the length of the
    replacement no member answers at `10.144.1.1`, so a device holding
    the tunnel has no network until its setting is off (personal
    members' direct paths still work throughout), and no device opens
    the tunnel during a replacement. Then run
    `mise x uv -- uv run ci-stack dns up --refresh` from the checkout that
    holds `.credentials/`, once the proxy serves the list of §1.7, without
    which it stops at the first resolver. Its refresh finds each resolver
    holding no configuration, and its update creates each resolver's
    resource again, the first-run setup making the account with the
    stack's own login before the rest of the configuration is written
    (declarative/dns.md §3). Nothing is typed into a wizard and no
    account is written by hand. The run goes from the checkout because
    CI's deploy is a plain `up`, which reads no instance, and the
    `ci-dns` identity reaches the API's port alone (§2.3). Until it,
    the LAN has no resolver, so the checkout resolves through another
    one, as it has to for the `physical` re-run before it; and a
    resolver's state directory has to be writable by its machine, or
    the instance exits before its wizard starts (`kluster-ops#515`).
    Last, read intrusion prevention's settings in the console against
    §4.4, which no stack writes back.
-   **The overlay moves to another network** — trigger: its network is no
    longer to be trusted, or is lost. The program makes the new network
    with the same members at the same addresses, so no record, flow rule
    or firewall row changes, and then each device is moved from the old
    network to the new one. **No device is ever on both**: the two carry
    one subnet, and a member of both sends on the one it joined first. A
    device on the new network and one still on the old do not reach each
    other, so steps 5 to 7 are one sitting, at home.

    From step 5 until the drift run of step 7 nothing reaches the site
    over the overlay, so every shell of the sitting is opened another way:
    the gateway and the homelab host at their LAN addresses, and the VPS over the internet. Commands run from the root of the checkout
    that holds `.credentials/`, unless a step names a host. Four things
    are the operator's: the tunnel off in step 1, the approval in step 3,
    the devices of step 8 and the word for step 9.

    1.  **Hold `main` and keep the state.** Every device that holds the
        tunnel (§2.2) switches it off. `main` is held from here until CI
        is proven in step 7, since a deploy in between would meet a site
        that is half moved. The deploy chain is idle, as
        [ci.md](../framework/ci.md) §3.3 step 1 reads it.

            mise x uv -- uv run dispatch hold <issue> '<why>'
            OLD=$(mise x uv -- uv run ci-stack physical stack output overlay_network_id) && echo "$OLD"
            mise x uv -- uv run ci-stack physical stack export --file .claude/before-move.json

    2.  **Take the old network out of state**, its members with it.
        Central keeps them all, and nothing is cut. The declaration keeps
        its `protect`, which `--force` steps over in state alone.

            mise x uv -- uv run ci-stack physical state delete --force --target-dependents \
                'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/network:Network::kluster-network'
            s=$(mise x uv -- uv run ci-stack physical stack --show-urns) && grep -F 'overlay:Overlay$' <<<"$s"

        The last line prints the CI identities (§2.6), and no network and
        no member. The identities stay, so CI keeps its node ids and
        `ZEROTIER_IDENTITY` is not synced again.
    3.  **Make the new network and every member**, in one `up` of the
        deploy chain.

            mise x uv -- uv run ci-stack physical preview --diff
            mise x -- gh workflow run deploy.yml --repo Aetf/kluster

        **The operator approves** once `plan-physical`'s log shows what
        the preview has to: a `+` on `zerotier:index:Network
        kluster-network`, a `+` on each roster member, and no other row
        but unchanged ones. A plan with no `+` on the network means that
        step 2 was not made. An `up` that failed at the network is §2.5
        step 1's. Nothing is cut: every device is still on the old
        network, and so is CI. `up-dns`, later in the same run, joins it
        too, so step 5 waits until the whole run has ended.
    4.  **Read the new network, and set its MTU**, before any device
        joins it.

            NEW=$(mise x uv -- uv run ci-stack physical stack output overlay_network_id) && echo "$OLD -> $NEW"

        Two equal ids mean that the `up` has not ended. The first ten
        digits of an id are the address of the network's controller, which
        derives from the controller's key. Where the move is for want of
        trust, **stop** if the two ids share them: the new network is on
        the same key. The MTU is set by §2.8's request and reads 1280.
        Then the readings Z2, Z3 and Z4 of
        [sources-of-truth.md](../sources-of-truth.md) §4 show the network
        as declared, and each roster member authorized at its address. Z3
        with `N=$OLD` shows the members still authorized on the old
        network, which the way back needs. Both networks can stand:
        Central counts a node on two of them once against the account's
        limit.

        **From step 3 to step 7 nobody runs `credentials derived sync`**,
        the bare form included: it would give CI the new id while the
        site is on the old network.
    5.  **The gateway**, on the device. From here CI has no path to the
        site until step 7, the tunnel has no next hop, and a device is off
        the overlay until it moves too. The machine itself is down for
        seconds.

            OLD=<old id> NEW=<new id>
            [[ $OLD =~ ^[0-9a-f]{16}$ && $NEW =~ ^[0-9a-f]{16}$ && $OLD != "$NEW" ]] &&
                cd /data/custom/machines/zerotier/state/networks.d && [ -f "$OLD.conf" ] &&
                systemctl stop systemd-nspawn@zerotier.service &&
                rm "$OLD.conf" && : > "$NEW.conf" &&
                systemctl start systemd-nspawn@zerotier.service
            leader=$(machinectl show --property=Leader --value zerotier)
            nsenter --target "$leader" --mount -- /usr/sbin/zerotier-cli listnetworks   # the new id alone, OK, 10.144.1.1/16
            ip -4 -br addr | grep -F 10.144.1.1/    # the name of the interface

        **The file is swapped with the machine down, and `zerotier-cli
        leave` and `join` are not used**: at 1.16.2 the `leave` timed out
        on this device and left the daemon's network API hung, with the old
        network still up. An empty file is enough, as at a first start
        (§1). An answer other than `OK` is read as §2.5 step 3 reads it.

        The interface's name follows from the network's id alone, so it is
        a new one, and the same on every Linux member that does not
        override it. Step 8 needs it.
    6.  **Every other `INFRA` entry of `conventions.overlay.ROSTER`**:
        today the homelab host and `Aetf-Arch-VPS`. One with no
        item here is moved as the homelab host is, or by what manages its
        daemon.

        -   **The homelab host**, as root. Its libvirt session is cut for
            the restart. The lines that name `NAME` or `devicemap` are the
            legacy cluster's, and go with it (below).

                OLD=<old id> NEW=<new id>
                NAME=$(ip -4 -o addr show | awk '$4 ~ /^10\.144\./ {print $2}')
                [[ $OLD =~ ^[0-9a-f]{16}$ && $NEW =~ ^[0-9a-f]{16}$ && $OLD != "$NEW" ]] &&
                    cd /var/lib/zerotier-one/networks.d && [ -f "$OLD.conf" ] &&
                    [ -n "$NAME" ] &&
                    systemctl stop zerotier-one &&
                    while ip link show "$NAME" >/dev/null 2>&1; do sleep 1; done &&
                    rm "$OLD.conf" && rm -f "$OLD.local.conf" &&
                    : > "$NEW.conf" && chown --reference=. "$NEW.conf" &&
                    echo "$NEW=$NAME" > ../devicemap &&
                    systemctl start zerotier-one

            The block stops at the first thing that fails, and changes
            nothing unless the host is on the old network and the new id
            is another one. A failure after the stop leaves the daemon
            down. Then:

                zerotier-cli listnetworks
                cat "$NEW.local.conf"
                nc -w 5 10.144.1.1 22 </dev/null

            They show the new id alone, `OK`, at `10.144.180.10/16`; the
            line `allowManaged=10.144.0.0/16`, which is the drop-in's to
            write ([homelab-host.md](homelab-host.md) §4); and the
            `SSH-2.0-` banner of the gateway.
        -   **Until the legacy cluster retires** (`kluster-ops#79`), its
            two nodes, the homelab host and `Aetf-Arch-VPS`, keep the
            interface name that their flannel is configured with, by the
            line that the block writes to `/var/lib/zerotier-one/devicemap`.
            The daemon takes the name only while no interface has it, and
            otherwise takes the derived one and says nothing, which is why
            the block waits for the old interface to go. The homelab host's
            change-set writes that file at each boot, so its line takes the
            new id too.

            The VPS is moved after the homelab host by the same block, as
            root, with `mv "$OLD.local.conf" "$NEW.local.conf"` in place of
            the `rm -f` where it has that file, since no drop-in writes one
            there. Its readings are its own: the address its roster entry
            places, and a settings file that holds what the old one held.
            Then its route to the other node's pods is put back by hand,
            `ip route replace <the homelab host's pod subnet> via
            10.144.180.10 dev <that name>`. The homelab host's own comes
            back by itself. That cluster's traffic between its nodes is cut
            from the homelab host's stop to this route.
    7.  **CI, and the hold.** Its secret follows the site, never ahead of
        it.

            mise x uv -- uv run credentials derived sync --only zerotier-network
            mise x -- gh workflow run drift.yml --repo Aetf/kluster

        Until the legacy cluster retires, kluster-code's repository holds
        a secret `ZEROTIER_NETWORK_ID` of its own, which is set to the new
        id by hand. CI is proven when the drift run's `physical` and `dns`
        jobs succeed: both join the new network, and the `zt-reading:` line
        of either shows `netconf=1280` (ci.md §2). Then
        `mise x uv -- uv run dispatch hold <issue> --lift` lets `main` go
        on.
    8.  **The personal devices**, each by its owner and in its own time,
        from wherever it is: it is authorized on the new network since
        step 3. A Linux device is moved as the homelab host is, without the
        legacy cluster's lines. On Windows, the tray menu leaves the old
        network and then joins the new one. On Android, the app deletes
        the old one and joins the new one in the DNS mode of §2.7. The
        firewall of `Aetf-Arch-XPS` names the interface in one of its
        zones, which takes the new name in that host's change-set.
    9.  **Delete the old network at Central**, on the operator's word,
        once no device in use is on it. It ends the way back. The id to
        delete is the one that step 1 exported:

            GONE=$(mise x -- jq -r '.deployment.resources[] | select(.type == "zerotier:index/network:Network") | .id' .claude/before-move.json)

        The two blocks of "Deleting a network at Central" below do the
        rest. In the list that the first prints, a device last seen after
        step 5 may still be on the old network, and `zerotier-cli
        listnetworks` there, or its app, says whether it is. Then
        `.claude/before-move.json` is deleted. A device that never moved
        joins the new network when it is next used.

    **Deleting a network at Central.** The two carry one name and one
    roster, so what tells them apart is the id. The step that sends you
    here sets `GONE`, the id to delete, in the shell that runs both blocks.
    The id to keep is what the stack holds. The first block shows the two,
    and when each member of the one to delete was last seen on it, one
    that never joined at the epoch:

        central() {
            { printf 'Authorization: token '; mise x uv -- uv run ci-stack physical config get zerotierApiToken; } |
                curl -fsS -H @- "$@"
        }
        two() {
            [[ $KEEP =~ ^[0-9a-f]{16}$ && $GONE =~ ^[0-9a-f]{16}$ && $KEEP != "$GONE" ]] ||
                { echo 'not two networks: nothing is sent'; return 1; }
        }
        NETWORKS=https://api.zerotier.com/api/v1/network
        KEEP=$(mise x uv -- uv run ci-stack physical stack output overlay_network_id)
        echo "kept: $KEEP, to delete: $GONE"
        two && members=$(central "$NETWORKS/$GONE/member") &&
            mise x -- jq -r 'sort_by(.lastSeen // 0)[] | "\((.lastSeen // 0) / 1000 | floor | todate) \(.name)"' <<<"$members"

    The second deletes it, and then prints the id of every network that
    Central still holds, the kept one alone:

        two && members=$(central "$NETWORKS/$GONE/member") &&
            mise x -- jq -e 'all(.[]; now - (.lastSeen // 0) / 1000 > 1800)' <<<"$members" &&
            central -X DELETE "$NETWORKS/$GONE" &&
            left=$(central "$NETWORKS") && mise x -- jq -r '.[].id' <<<"$left"

    It sends nothing where an id did not read or where the two are equal,
    and deletes nothing, printing `false`, where a member was seen in the
    last half hour: a device forgotten on the deleted network loses the
    overlay. A device that has just moved is waited for, and the block is
    run again.

    **The way back** is whole until the hold is lifted. Each device that
    has moved is put back by its own step, with the two ids exchanged.
    Then the program gets the old network back:

        GONE=$(mise x uv -- uv run ci-stack physical stack output overlay_network_id) && echo "$GONE"
        mise x uv -- uv run ci-stack physical stack import --file .claude/before-move.json

    Where CI had the new id, the `sync` of step 7 gives it the old one
    again, and kluster-code's secret is set back by hand. Last, the new
    network, which `GONE` holds from ahead of the import, is deleted by the
    two blocks above. The import puts back the whole of `physical`'s state
    as step 1 found it, and so forgets what a later deploy made. So once
    another deploy has run, what is left of the way back, until step 9, is
    a single device's own.

    **Until the declaration of the gateway's daemon names no network
    (`kluster-ops#1596`), two of its files take the new id too**, by a
    pull request that changes `conventions.overlay.NETWORK_ID`, after the
    hold is lifted and before the old network is deleted. Until it is
    applied the daemon runs on the client's defaults, since its settings
    file names the old network. The plan has four rows, each a
    `DeviceFile`: the settings file created under its new name, the initial
    state replaced, the machine's settings file updated, and the old
    settings file deleted. The `up` restarts the gateway's machine three
    times, and each restart cuts the path that the run dials over: a run
    that fails at one is run again, and goes on from there. The run of
    2026-12-25 went through all three at once. After it,
    `zerotier-cli listnetworks -j` on the device shows `allowGlobal` true,
    which the declared file alone sets, and
    `/data/custom/machines/zerotier/state/networks.d/<old id>.local.conf`,
    an empty file that the old bind left, is removed by hand.

    **Where the old network is lost**, there is no way back, and CI has no
    path to the site. So step 3 is a run from the checkout with
    `gatewayBootstrapHost` set, made as steps 1 and 3 of §2.5 make the
    network and its members, and what steps 4 and 9 say of the old network
    falls away.

    **Done on 2026-12-25** (`kluster-ops#1571`), with the old network
    standing, which was deleted on 2026-12-26. Step 3 planned 14 creates,
    the network and its 13 members, beside 221 unchanged rows. The gateway
    was on the new network within two seconds of its start, and the drift
    run of step 7 had passed less than ten minutes later. Neither the way
    back nor the case of a lost network has been run.
-   **A resolver's login rotated, or its account lost** — trigger: a
    new `adguardPassword`, or a resolver refusing the stack's login. No
    endpoint changes an account, so each resolver is reset in turn, and
    **no `up` of the stack may record the new login before the last
    pass** — CI's `up-dns` included, which runs the moment a new
    `Pulumi.dns.yaml` reaches `main`. A refresh dials with the login the
    last update recorded in state, failed updates included
    (framework/pulumi.md §5.3): once the new one is recorded, the first
    pass's refresh sends it to the resolver not yet reset, which
    refuses it, and the run fails before it writes anything, leaving
    the reset resolver answering no DNS. So:
    1.  Where the login rotates, record it with
        `credentials derived adguard record`, and keep the changed
        `Pulumi.dns.yaml` off `main` until step 5.
    2.  Ask for the list of Sony's names first,

            curl -sS --noproxy '*' http://10.0.5.180/sony.txt | grep -c 'client='

        which prints about 120, and reset nothing until it is served
        (§1.7). A resolver refuses to add a list that it cannot have, and
        the run of step 3 then fails: the resolver answers the home's
        names, and lacks that list alone. Once the list is served, run
        step 3 again without its `--refresh`: where the login rotates, the
        failed run has recorded the new login, and a refresh would send it
        to the other resolver, which refuses it (framework/pulumi.md
        §5.3). With the list served, reset the resolver that
        `conventions.gateway.RESOLVERS` names first, since the other's
        configuration waits for its (declarative/dns.md §3): stop its
        machine with
        `systemctl stop systemd-nspawn@<name>.service`, which its
        restart policy does not act on; move
        `/data/custom/machines/<name>/state/AdGuardHome.yaml` aside, and
        start the machine again, which then comes up in first run.
    3.  Run `mise x uv -- uv run ci-stack dns up --refresh --continue-on-error`.
        Its refresh drops the reset resolver's resource, and its update
        sets that resolver up and writes its whole configuration. Where
        the login rotated, it then exits non-zero at the other
        resolver's configuration, which refuses the new login, at the
        cost of that one refused login; `--continue-on-error` lets every
        step that does not wait on that resolver finish past the
        refusal. The other resolver serves meanwhile on its
        configuration.
    4.  Ask for the list again, reset the other resolver as step 2
        resets the first, and run
        `mise x uv -- uv run ci-stack dns up --refresh`.
    5.  End with a plain `mise x uv -- uv run ci-stack dns up`, which records
        the current login in state, then land the stack file on `main`.

    The instance's `data/` keeps its query log, its statistics and its
    list cache across the reset. The other correct form resets both
    resolvers and runs step 4 once, at the cost of the LAN having no
    resolver for that run.
-   **A resolver's release taken back** — trigger: a pin of AdGuard Home
    moved, and the resolver answers wrongly or not at all while its
    machine is active. AdGuard Home's release notes do not always say
    that the configuration's schema moved. The number is
    `LastSchemaVersion` in `internal/configmigrate/configmigrate.go` of
    each release's source, and the last line of the file.

    Before a pin moves, the file is copied beside itself, where neither
    the machine nor the push looks at it:

        ssh gw 'cd /data/custom/machines/<name>/state && cp -p AdGuardHome.yaml AdGuardHome.yaml.before && tail -n 1 AdGuardHome.yaml.before'

    The way back depends on whether the device still has the tree that
    the push displaced, which it has until the next push of this
    machine's root filesystem. The other resolver serves throughout.

    1.  Hold `main`, on the issue that the pin moved under, opened again
        if the merge closed it:

            mise x uv -- uv run dispatch hold <issue> '<name> went back by hand, and its pin goes back next'

        The hold stops no run that is made already. Until the pin is
        back, every plan of `physical` names this machine's root
        filesystem, and its apply lands the newer release again, on the
        file that has just gone back. So none is approved but that of the
        revert.
    2.  Ask for the release in the tree beside the running one:

            ssh gw '/data/custom/machines/<name>/rootfs.kluster-superseded/opt/AdGuardHome/AdGuardHome --version'

        -   **The old release**: the next step puts it back.
        -   **The new one**: the swap has been made. It is not made
            again, since a second one goes forward and rewrites the file.
        -   **No such file**: the tree is gone. Step 4 comes first, and
            then step 5.
    3.  Put the file and the tree back. The command is sent once, and
        where the connection broke off, step 2 says whether it was made.
        It asks for the copy and the tree before it stops the machine,
        which nothing else would start again. Done, it prints the old
        schema's number. Where it prints nothing, it has touched nothing:
        there is no copy, or no tree beside the running one:

            ssh gw 'cd /data/custom/machines/<name>/state && test -f AdGuardHome.yaml.before && test -d ../rootfs.kluster-superseded && systemctl stop systemd-nspawn@<name>.service && cp -p AdGuardHome.yaml.before AdGuardHome.yaml && /data/custom/bin/machine-rollback <name> && tail -n 1 AdGuardHome.yaml'

    4.  Revert the pin on `main`, by a pull request that names the held
        issue, and let `physical` apply it. It lands the old tree again
        and restarts the machine once more.

        **The provider goes back in the same pull request where the old
        release lacks a call that it makes**
        (`src/kluster/providers/adguard/`), and has to serve the other
        resolver's release too. It asks for 1.0.1 or later. A release
        below that has no `PUT` for `safebrowsing` and `parental`, and is
        written by the `enable` and `disable` of each, which 1.0.3 still
        takes. One below 1.0 also reads `load_balance` back as an empty
        `upstream_mode`, which the provider has to take as the same. Until
        the provider is back, the old release answers as it did, and a
        refresh of `dns` names that field as drift. An `up` then restarts
        the DNS server to write it, and cannot switch the two. In the
        deploy of the revert, `dns` follows `physical`, and fails where
        this resolver waits for step 5, which step 6 makes good.
    5.  Where step 3 was not made, the old release now ends and starts
        again every second. Put the file back under it, with the machine
        stopped, so that it never reads a half of it. This prints the old
        schema's number too, and nothing where there is no copy:

            ssh gw 'cd /data/custom/machines/<name>/state && test -f AdGuardHome.yaml.before && systemctl stop systemd-nspawn@<name>.service && cp -p AdGuardHome.yaml.before AdGuardHome.yaml && systemctl start systemd-nspawn@<name>.service && tail -n 1 AdGuardHome.yaml'

    6.  Once `ssh gw 'dig @<address> cloudflare.com +short'` prints an
        address, run `mise x uv -- uv run ci-stack dns up --refresh`
        from a checkout that has the revert, which writes what the
        declaration gained since the copy, and lift the hold with
        `mise x uv -- uv run dispatch hold <issue> --lift`.

    The query log and the statistics are in `data/`, which both releases
    read. With no copy, the resolver is reset and set up again as step 2
    and step 3 of the playbook above have it. The copy goes once the
    release stays:
    `ssh gw 'rm /data/custom/machines/<name>/state/AdGuardHome.yaml.before'`.

An entry below whose trigger is a finding of §1.6's readings —
`gateway-health`'s, one `check-gateway` raises of its own, or its
check-in timer's — is the one that finding names by its title. An
entry whose trigger is a symptom, such as the uplink's own record of a
window, is reached by that symptom. Every command runs on the device
unless the entry says otherwise.

-   **A declared machine not running** — trigger: `gateway-health`
    reports `systemd-nspawn@<name>.service` not active. Its drop-in
    restarts a machine every five seconds (§1.1), so one that stays down
    is one that cannot start: `journalctl -u systemd-nspawn@<name>.service`
    says why. A push that just displaced its tree is undone by
    `machine-rollback <name>` (§1.1), and a resolver's by "A resolver's
    release taken back" above; a machine whose settings file or
    link is gone is put back by running
    `/data/on_boot.d/30-nspawn-units.sh` and then
    `/data/on_boot.d/40-machines.sh` by hand (§1.1). The overlay member down is also "ZeroTier container
    down on the UDM" above, for what it takes with it.
-   **A machine's port off its bridge** — trigger: `gateway-health`
    reports a running machine whose port has no master, or a master
    other than the bridge its settings name; the finding quotes the
    port by the name the device gives it (§1.6). Run
    `/data/custom/bin/gateway-health` again first: two readings report
    a device that has nothing to repair, and a second run does not
    repeat either. One is a run that lands between a controller apply
    detaching the port and the watchdog restoring it. The other is a
    machine that stops between its unit reading active and `machinectl`
    naming its leader, which the finding reports as `machinectl` naming
    no leader. A finding that does repeat is a port the watchdog did not
    restore, since it restores a master a port lost while the bridge
    stands and the port's machine is found (§1). `journalctl -u
    nspawn-bridge-watchdog` says whether it saw the port: each restore
    it made is a `FIX: Re-attaching` line naming the port, and a
    `WAIT: No machine found for` line names the ports it saw and left as
    they were. One such line at a machine's start or stop is ordinary.
    With the port still off its bridge, it has one of two causes, and the
    watchdog attaches the port within seconds of the repair of either:

    -   **The machine's settings file is missing from
        `/etc/systemd/nspawn`, or names no bridge.** Run
        `/data/on_boot.d/30-nspawn-units.sh`, which copies the declared
        one back.
    -   **`machinectl`, or the machine's `host0`, gave no answer**, for a
        machine whose name is longer than 12 characters, the only kind
        the watchdog asks. The finding quotes what either said.
        `systemctl status systemd-machined.service` says why, and
        `systemctl restart systemd-machined.service` stops no machine.
        Where it was `host0`, restart the machine:
        `systemctl restart systemd-nspawn@<name>.service`.

    A finding that quotes no port, since `machinectl` named no leader or
    `host0` no port, does not say whether the port is on its bridge.
    `ip -o link show | grep ' vb-'` lists every port with its master,
    and `grep ^Bridge= /etc/systemd/nspawn/*.nspawn` lists every
    machine's bridge. A port is `vb-` and its machine's name, or for a name longer than 12
    characters, its first 8 characters and 4 of a hash.

    A watchdog that is not active is also "A delivered unit disabled or
    failed" below. `ip -br link show master <bridge>` lists the ports
    the bridge holds, and `ip link set dev <port> master <bridge>`, the
    command the watchdog runs, attaches a port by hand. A bridge that is
    itself gone, where `ip link show <bridge>` fails, is the failure §1
    says nothing here answers: the watchdog skips it, and the port is
    attached once the controller has brought the bridge back.
-   **The boot chain's last run failed** — trigger: `udm-boot.service`
    is not active. Every script of the chain runs whatever an earlier
    one exits with (§1.2), so `journalctl -b -u udm-boot.service` names
    the one that failed. The common case is `10-packages.sh`, which
    names the members it could not install. Its record,
    `/data/custom/dpkg.history`, outlives the journal and says what the
    run found at dpkg's lock, whether it retried, and how it ended. On
    an offline boot, run `/data/on_boot.d/10-packages.sh` again, with no
    argument, once apt is reachable. A lock held past the wait names its
    holder: once that process is gone, run the script again the same
    way. An install that failed again after `dpkg --configure -a` is
    the finding, and the record says whether dpkg died again, and for
    each death what the kernel and the firmware's restore said of it;
    running the script again once the cause is answered completes the
    set through apt. Once the cause is
    gone, `systemctl restart udm-boot.service` runs the chain as a boot
    does, and the unit is active again.
-   **A delivered unit disabled or failed** — trigger: `gateway-health`
    reports one of the persistence layer's units not enabled or not
    active. `systemctl status <unit>` and its journal say which. A
    disabled unit, or one whose live copy is gone, is put back by
    `/data/on_boot.d/20-units.sh`, which installs, enables and starts
    every unit it holds a source for; a source that is gone is drift
    the next `physical` preview reports, and an apply writes it back. A
    unit that runs an executable fails when the executable does, and its
    journal holds the executable's own words.
-   **The routing daemon not holding the declared peer** — trigger:
    `gateway-health` reports the session's neighbor absent from the BGP
    daemon's answer, held at another remote AS, or no answer at all.
    The suite runs while the site holds its BGP configuration switched
    on, and stops when it holds none (§1.3), so the first reading is a
    `physical` preview: the configuration's `diff` reads the controller,
    and one deleted, switched off or edited on the console's BGP page
    is a planned update, whose apply writes the declared configuration
    back and starts the suite as an upload does. A neighbor at another
    AS is a configuration the declaration does not render, and reads
    the same way. A preview that plans nothing while the daemon still
    does not answer is a controller holding the declared configuration
    and not running the suite for it, or a firmware that moved the
    suite, which a missing `vtysh` says outright: §1.3's readings of how
    the firmware runs it — `pgrep -a bgpd` with its parent and control
    group, and `vtysh -c 'show running-config'` — say what moved, and
    the declaration follows them.
-   **The offline cache would not carry an offline boot** — trigger:
    `10-packages.sh --check` fails, and its reasons are the finding.
    `/data/on_boot.d/10-packages.sh --refresh`, with apt reachable,
    resolves the cache again; `10-packages.sh --check` printing nothing
    afterward is the pass. A refresh that keeps failing on a download
    is the case §1.2 describes for an archive that no longer serves the
    installed version.
-   **The device's base moved** — trigger: `gateway-health` reports
    `/etc/debian_version`, `dash`, `/bin/sh`, `systemd` or `python3`
    against `DEVICE_BASE` and `PYTHON_MIN_MINOR` (§1.6). The finding says
    what the device reads; what depends on it moves first, by hand:
    -   **Another Debian release** can bring another zstd, whose release
        `mise.toml`'s `conda:zstd` pin follows, so that the suite runs
        `gateway-health` with the zstd the device has. Read the
        device's:

            ssh gw 'zstd --version'

        It prints one line with the release in it after a `v`, such as
        `v1.5.7` for 1.5.7. Where that is the pin's `version`, nothing
        moves. Otherwise, from the root of a checkout, set the pin's
        `version` to it, and the release and the Debian release that
        the comment above the pin names. Where the pin's major or minor
        moved, set `allowedVersions` in the `conda:zstd` rule of
        `renovate.json5` to the new line. Then `mise lock conda:zstd`
        moves the pin's entry in `mise.lock`, and the three files land
        in one pull request. `tests/test_conda_pins.py` fails where the
        bound and the pin disagree.

        Where `mise lock` fails to solve the release, the channel has no
        build of it, whatever cutoff the message names.
        `mise ls-remote conda:zstd` lists the releases it has. The pin
        then takes the last of them before the device's, so that the
        suite runs no option the device lacks, and its comment says
        which release the device runs.
    -   **Another `dash` package**, a revision within the release or
        another Debian release's, moves `mise.toml`'s `http:dash` pin to
        that package, at the version the finding quotes
        ([operations.md](../operations.md) §1). `tests/test_dash_pin.py`
        holds the pin's version equal to `DEVICE_BASE`'s, so the two
        move in one change.
    -   **A `/bin/sh` other than dash** is not a version move: the
        device's `#!/bin/sh` scripts no longer run under dash, so the
        shell the suite runs them under (`tests/device_shell.py`) is
        replaced, and the pin with it. Dash at another path, which a
        merged `/usr` gives, moves the declaration alone.
    -   **A systemd on the other side of 258** sends §1's paragraph
        on `machinectl terminate` back to be measured again, with the
        comment in `machine-dropin.conf.j2` that states which side the
        device is on. Nothing this program runs uses the verb, so the
        measurement is no step of an upgrade's window: it is made on
        another day, with the operator present, on one resolver while
        the other answers. The LAN's second resolver, `10.0.5.4`,
        answers nobody until its machine is back. Not tried on this
        device in this form:

            ssh gw 'dig @10.0.5.3 cloudflare.com +short; systemctl show -p ActiveState -p NRestarts systemd-nspawn@adguard-bob.service'
            ssh gw 'machinectl terminate adguard-bob'
            ssh gw 'systemctl show -p ActiveState -p NRestarts systemd-nspawn@adguard-bob.service'

        The first prints an address, `ActiveState=active` and the count
        of restarts before; without the address or the count, nothing is
        terminated. The last is run until it stands still for a minute.
        `active` with a higher count is the machine come back, as
        expected from 258 on. `inactive` is the unit stopped, as below
        258, and
        `ssh gw 'systemctl start systemd-nspawn@adguard-bob.service'`
        starts it. `active` with the count of before is a verb that
        ended nothing. The measurement ends once
        `ssh gw 'dig @10.0.5.4 cloudflare.com +short'` prints an
        address.
    -   **Missing or older `python3`**: `kluster-ddns` (§4.2 rule 9) runs
        directly on the firmware's Python 3 standard library (`3.12+`). If
        a firmware update drops `python3`, add it to the persistence layer's
        package set (`10-packages.sh`) or check whether it moved off `PATH`.
    -   **Whichever fact moved, §1's readings of the base are taken
        again**: the `systemctl --version` line and the device's
        shells, each restated with the date and the firmware it was
        read on.
    -   **Then the declaration moves**: `DEVICE_BASE` in
        `kluster.components.gateway` takes what the device reads, and
        the `physical` push that delivers it clears the finding.

    A firmware update that moves the base can move the PD lease's
    format too, which no reading of the base covers: re-read
    `/data/udapi-config/pd.leases` against the shape §4.2 records, and
    look again for a controller field that carries the held delegated
    prefix with its length, which is the condition for removing the
    lease read. Step 12 of [operations.md](../operations.md) §2.10 has
    the command that looks for it, and takes it after a release of the
    Network application too.
-   **The site's delegated prefix length changed** — trigger:
    `gateway-health` reports that `/data/udapi-config/pd.leases`
    delegates a prefix whose length differs from
    `conventions.DELEGATED_PREFIX_LEN` (`/60`, §1.6). Confirm the new
    length in `/data/udapi-config/pd.leases` and in the gateway's WAN
    DHCPv6-PD settings. If the ISP changed the delegated prefix size
    (for example, to `/56` or `/64`), update `DELEGATED_PREFIX_LEN` in
    `src/kluster/conventions/site.py`, verify that the new length still
    numbers every site network (`tests/test_conventions.py`), and
    deploy `physical` and `k8s-base` so `gateway-health` and
    `worker-gua-sync` (declarative/cluster-infra.md §2) follow the new
    length.
-   **The PD lease no longer reads as declared** — trigger:
    `gateway-health` reports the lease missing, a bridge's line missing,
    duplicate or malformed, or a bridge missing or off the `::1/64`
    gateway address of the `/64` its lease line names (§1.6); or a
    `physical` preview refuses at the read, naming the file and the
    line. If the
    lease line is well-formed and the bridge itself lacks its `::1/64`,
    check `ip -6 addr show dev <bridge>` and the gateway's DHCPv6-PD
    client. Otherwise, the read is the workaround of §4.2, and its
    parser knows one format. Compare the file with the shape §4.2
    records and with the suite's copy of it (`tests/data/pd.leases`); a
    changed format is a fix to `kluster.providers.pd_lease`'s parser,
    with the copy replaced by the new file's lines, its prefix
    rewritten under `2001:db8::/32`, and the provider's version moved.
    Until it lands every `physical` run stops at the read.
-   **The firmware's policy rules exposed to removal** — trigger:
    `gateway-health` reports `ip -4 rule` or `ip -6 rule` holding no
    rule that looks up `main`, a link `networkd` manages, or an option
    of the declared drop-in not reading as declared (§1.6). It is also
    the reading to take at the device's shell after a controller apply,
    since a gateway whose rules are gone cannot send the daily mail. **One rule holds
    throughout: `networkd` is not restarted while a link is managed and
    the guard does not read clean**, because that restart runs the
    removal at once. Read `networkctl list` and
    `systemd-analyze cat-config systemd/networkd.conf` first; the
    finding says which applies:
    -   **An option not as declared**: the `# <path>` line above the
        assignment names the file that sets it. The declared drop-in
        missing is put back, with a restart under it, by
        `/data/on_boot.d/05-networkd.sh`. A later-sorted file is the
        firmware's or one placed by hand, and is not this program's to
        remove: one the firmware ships is a change of the firmware's
        intent, which the workaround's removal condition in §1.2 is
        read against.
    -   **A managed link**: `networkctl status <link>` names the
        `.network` file applied to it. A `vb-*` port that the declared
        `.network` should have matched is the file missing from
        `/etc/systemd/network`, or an earlier-sorted file matching
        first; with the guard reading clean,
        `/data/on_boot.d/05-networkd.sh` puts the file back and restarts
        `networkd` onto it. Any other link is the firmware's or one
        configured by hand, and with the guard clean costs the firmware
        nothing.
    -   **No rule looks up `main`**: the gateway routes none of its own
        packets, so the device answers only at its console. The rule set
        is the firmware's, and this program writes none of it. Once the
        other two readings are clean, a reboot has the firmware build it
        again. With those two clean, both files are in `/etc` when
        `networkd` first starts; on a boot that did not carry `/etc`
        across, no machine is enabled until the chain has put them back
        (§1.2).
-   **The check did not run** — trigger: `check-gateway`'s session to
    the device failed, `gateway-health` is missing, or it exited non-zero
    with no output. A device that does not answer is "ZeroTier container
    down on the UDM" above, by its side door. A missing executable is
    drift the next `physical` preview reports, and an apply writes it
    back. Otherwise, run `/data/custom/bin/gateway-health` by hand and
    read what it writes to stderr.
-   **The check stopped checking in** — trigger:
    `timer.homelab_ops_check_gateway` expired, and Home Assistant pushed
    "no check-in from homelab-ops/check-gateway": no run of
    `check-gateway` has checked in for 36 hours (§1.6, step 5). On the
    homelab host, as the user that owns the unit,
    `systemctl --user list-timers check-gateway.timer` shows the timer
    with a next run, and one missing from the list is started with
    `systemctl --user enable --now check-gateway.timer`. Then
    `systemctl --user status check-gateway.service` reads the last run.
    A failed unit's journal, `journalctl --user -u
    check-gateway.service`, names whether the run or its check-in
    failed; a run that hangs is `active (running)` well past 08:33. A
    check-in that exited 0 while the timer did not restart landed on a
    webhook id nothing is registered under: make the webhook automation
    again in Home Assistant, write its URL into
    `~/.config/check-in/check-gateway.url` without echoing it, and commit
    the file in yadm. Then `systemctl --user start
    check-gateway.service`, and the timer restarts.

    That run reads the WAN port's losses of carrier in the window before
    it that §1.6 reading 11 gives. Where the last run that checked in is
    older than that, the losses between the two are in no run's
    findings. The same holds after the homelab host was off for as long,
    when Home Assistant was off with it and pushed nothing meanwhile
    ([operations.md](../operations.md) §4, "The homelab host's
    check-in"). The device's log is then read from the homelab host:

        ssh gw 'ls -l /var/log/kern.log*
          for f in /var/log/kern.log*; do zstd -cdf "$f" | head -n 1; done | sort | head -n 1
          zstd -cdf /var/log/kern.log* | grep -a "eth8: link down" | sort'

    It prints the files it reads, then the oldest line they hold, which
    is where the log starts, and then each loss in order of time, every
    time at the device's own offset. Nothing after the list of files and the
    oldest line means no loss since the log's start, and a part of the
    gap older than that start is not in the log, so this reading says
    nothing of it. A session that
    printed no list of files read nothing, and a file that an error names
    was not read whole, unless the list gives its size as 0: `zstd` calls
    an empty file an unexpected end, and it holds nothing. A loss in the
    gap is answered by "The WAN port lost carrier" below.
-   **The proxy's certificate is not renewing** — trigger: a probe from
    the LAN finds no certificate served for a name, one that does not
    verify for it, or one with fewer than 21 days left. Each HTTPS site
    block renews its own wildcard, so the name says which zone. Read the
    challenge in `journalctl -u systemd-nspawn@caddy.service` as §1
    describes: a propagation timeout that repeats, or the registrar
    refusing the token. The token's zones are §1.5's, and a token that
    was revoked or expired is minted again (credentials.md §3).
-   **The autobackup is not copied off the device** — trigger:
    `gateway-backup.service` failed, the newest autobackup on the device
    older than eight days is missing from `~/.config/gw-backups/unifi/`,
    or the newest one on the device is older than 32 days. On the
    homelab host, `journalctl --user -u gateway-backup.service` names
    the transfer that failed. `rsync` missing on the device end is a
    firmware update the offline install did not survive, which is the
    boot chain's entry above. No recent autobackup on the device at all
    is the controller's schedule, a console setting. Then
    `systemctl --user start gateway-backup.service` takes a copy.
-   **The uplink's own record of a window** — trigger: failures close
    together in time, each of which crosses the uplink, such as a CI
    join that does not reach the gateway, a stale check against B2, or
    a node's lost watches of the API server; or any question of whether
    the home's internet was down at a given time. The device keeps a
    record of its WAN in the controller's database, which answers on the
    device alone (§1.6 reading 10). It holds each bucket of statistics as
    one binary document (RFC 8949), so the homelab host reads the rows
    over SSH and decodes them there, from the root of a checkout, and
    nothing is written. The window's ends are UTC times, such as
    `2026-12-18T04:35:00Z`; `<start>` is in the window and `<end>` is
    not:

    ```sh
    ssh gw 'runuser -u postgres -- psql -v ON_ERROR_STOP=1 -qXAt "port=5434 dbname=unifi-network options=-cdefault_transaction_read_only=on"' <<'SQL' |
    set timezone = 'UTC';
    select to_char(timestamp, 'YYYY-MM-DD"T"HH24:MI"Z"'), encode(data, 'hex')
    from stats.stat_buckets_of_5_minutes
    where schema_name = 'wanBySite' and timestamp >= '<start>' and timestamp < '<end>'
    order by timestamp;
    SQL
    mise x uv -- uv run --no-project --with cbor2==6.3.0 python -c '
    import sys, cbor2
    for line in sys.stdin:
        at, data = line.strip().split("|")
        for group in cbor2.loads(bytes.fromhex(data))["nested"]["byNetworkGroup"]:
            if group["keys"] == ["WAN"]:
                wan = group["values"]
                total, weight = wan["avgLatencyMs"] or (0, 0)
                print(at, wan["downtimeS"] or 0, wan["uptimeS"] or 0, total / weight if weight else None)'
    ```

    It prints each bucket's start, the seconds the uplink was down in it,
    the seconds it was up, and the WAN's average latency in ms. The two
    sum to the bucket's span. Where they fall short of it, or a bucket
    has no row, the controller recorded nothing for the rest, which says
    nothing of the uplink. For a longer window, `stat_buckets_of_1_hour`,
    `stat_buckets_of_8_hours` or `stat_buckets_of_1_month` takes the
    place of `stat_buckets_of_5_minutes`. `ON_ERROR_STOP` makes a query
    the server refuses exit other than 0, so an empty answer is never a
    failed one.
    -   **The rows.** `schema_name` selects the statistic, and
        `wanBySite` is the site's WAN. `timestamp` is the bucket's start;
        the 8-hour buckets start at 00:00, 08:00 and 16:00 UTC. A bucket
        has a row only once it has closed, so the newest stretch of a
        window is the 5-minute table's to read.
    -   **The fields.** `stats.stat_bucket_schema_versions` names every
        field of a statistic, in its `bucket_shape`. `downtimeS` is the
        seconds the uplink was down in the bucket and `uptimeS` the
        seconds it was up, and either is null where it has none. A field
        whose shape is `average`, such as `avgLatencyMs` and
        `avgAvailabilityPct`, is a pair: a weighted sum, and the weight
        it is divided by.
    -   **`WAN` and `WAN2`.** `WAN` is the controller's network group for
        "Internet 1", which carries the uplink. `WAN2` is the second WAN
        port, which carries none: it reads its whole bucket as downtime,
        about 300 s in every 5-minute row, so its `downtimeS` is never an
        outage.
    -   **How long each resolution is kept.** The controller's settings
        `data_retention_time_in_hours_for_<scale>_scale`, in the
        `dynamic_part` of the row of `config.setting` whose key is
        `super_mgmt`, name 24 hours for the 5-minute scale, 168 hours for
        the hourly one and 8,760 hours for the monthly one. None names
        the 8-hour scale. How far back a table reaches is read off its
        oldest row, and an outage older than that is an event alone.
    -   **Each outage as an event.** The table `logs.downtime` holds one
        row per outage of a WAN port that the controller counted, which
        can leave out one of some seconds: `timestamp` is its start, in
        milliseconds since the epoch, and `downtime_in_seconds` its
        length. The query selects outages by their start, so one already
        under way at `<start>` is listed only by a window that starts
        earlier, while the buckets show it regardless.

        ```sh
        ssh gw 'runuser -u postgres -- psql -v ON_ERROR_STOP=1 -qXAt "port=5434 dbname=unifi-network options=-cdefault_transaction_read_only=on"' <<'SQL'
        set timezone = 'UTC';
        select to_char(to_timestamp(timestamp / 1000), 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), downtime_in_seconds
        from logs.downtime
        where wan_network_group = 'WAN'
          and to_timestamp(timestamp / 1000.0) >= '<start>' and to_timestamp(timestamp / 1000.0) < '<end>'
        order by timestamp;
        SQL
        ```

        An outage still under way has its row already, and the
        controller extends its length every five minutes. The second
        port's outages are there too, under `WAN2`, and they are no
        outage of the uplink. No setting names the table's retention, so
        how far back it reaches is read off its oldest row. Where the
        events and the buckets disagree, the buckets are the record.
    -   **What the reading tells apart.** Downtime in the window means
        the uplink failed, and the failures in it that cross the uplink
        share that cause. No downtime and a steady latency, in buckets
        whose uptime fills them, mean the controller counted no outage.
        That does not rule out a loss of some seconds, with the port's
        carrier lost or kept, since the controller does not count every
        one: for such a loss the kernel's log and the port's
        `tx_timeout` counters are the record. So the failures are
        separate faults only once the reading below names no loss of
        either kind.
    -   **A loss of the uplink with no carrier loss**, such as a transmit
        timeout: a transmit queue of the port stops, and the driver
        resets the port once the queue has stood for six seconds.
        `gateway-health` does not report one, since its reading is of
        `link down` alone. The reading that names one is of the kernel's
        log and the port's own counters, from the homelab host:

        ```sh
        ssh gw 'uname -r; uptime -s; ethtool -i eth8
          zstd -cdf /var/log/kern.log* | grep -aE "eth8: link|NETDEV WATCHDOG|eth8: Transmit timeout"
          grep . /sys/class/net/eth8/queues/tx-*/tx_timeout'
        ```

        The log's times are at the device's offset, and `uptime -s` is
        the device's local time.
        -   **`eth8: link down` in the window** is a loss of carrier
            after all, and "The WAN port lost carrier" below answers it.
        -   **`tx_timeout` counts each queue's transmit timeouts since
            boot**, and gives no time. At 0 on every queue, with the boot
            before the window, there was no transmit timeout in it. Above
            0, one happened since the boot, and whether in the window is
            what the counter alone cannot say. A count that rose between
            a reading before the window and one after it puts a timeout
            between the two, so the reading is kept with its time, for
            the next loss to be read against.
        -   **`NETDEV WATCHDOG: eth8 (r8125): transmit queue <n> timed
            out` in the window** names a transmit timeout, at its time.
            Linux 4.19, the device's kernel, writes that line once in a
            boot, for the first timeout on any port, so its absence says
            nothing of a later one (`WARN_ONCE` in `dev_watchdog`,
            `net/sched/sch_generic.c`).
        -   **`eth8: Transmit timeout reset Device!`** is the driver's
            own line, one for each timeout, so in the window it names
            one, at its time. The vendor's `r8125` writes it in release
            9.013.02 and writes nothing in 9.011.00, and `ethtool -i`
            names the release the device runs. On a driver without it,
            its absence says nothing.
        -   **None of these, over counters that did not move**, points the
            reader past the port, at the modem or the provider, and the
            modem's event log at that time is the next reading.
-   **UPnP answers other networks than rule 8 names** — trigger:
    `gateway-health` reports a subnet whose network does not opt in to
    UPnP, a network that opts in and §4.2 rule 8 does not name, or the
    controller's database not answering the query (§1.6 reading 10).
    The opt-in is `upnp_lan_enabled` on each network's object, set from
    the WAN's UPnP panel, and the server LAN's is held in the console
    (§4.2 rule 8):
    -   **The server LAN does not opt in**: in the console, open
        Settings → Internet → Internet 1 → Advanced (Manual) → UPnP,
        and add `Default` to the LAN networks it answers, with NAT Port
        Mapping Protocol and Secure Mode on beneath it. The save writes
        `upnp_lan_enabled` on each network chosen, and the site's UPnP
        settings, which are the census's, so the panel is saved at the
        census's values: UPnP, NAT-PMP and secure mode on, toward
        Internet 1, the primary WAN. The weekly drift run's refreshed
        preview shows a save that left them otherwise, and
        `pulumi up --refresh` puts them back (framework/ci.md §3.2).
    -   **Another network opts in**: take that network out of the same
        panel's LAN networks. On the cluster network the weekly drift run's
        refreshed preview shows the change as well, and it is put back in
        the console: `up --refresh` would update the network, which the
        pinned provider writes whole, sending the fields it does not
        model at zero (§4.2, the adoption rules).
    -   **The database does not answer**: the finding quotes what the
        client said, and its exit status says which end failed. At 2,
        `psql` opened no session. The database is the device's own
        PostgreSQL server, which the controller is a client of, so it
        answers while the controller restarts, and one that stays silent
        is a fault of that server, or a firmware that moved its port. At
        1, the server refused the query: a release of the Network
        application moved the table or a column the query names, and
        `UPNP_QUERY` follows it. A release that renamed the key inside
        `dynamic_part` reads as the server LAN not opting in while the
        console shows that it does.

    Then run `gateway-health --state` again; it reports nothing once
    the networks that opt in are rule 8's.
-   **A public name of the home off the WAN address** — trigger:
    `gateway-health` reports a host name `kluster-ddns` keeps, such as
    `worker.wan.ucw.phd` (the target of `home.front.unlimited-code.works`)
    or `homelab.h.ucw.phd`, whose
    published `A` or `AAAA` disagrees with live kernel addresses, has more
    than one record, is missing when expected, or could not be read from
    the public resolver (§1.6 reading 14). Over that address family what
    the name leads to is out: every name at the front, or the host's ssh
    from away. A record still pointing at an address the home gave up leads
    to whoever holds it now.

    **Where the resolver failed**, the finding says so, with what `dig`
    said, and says nothing of the record. The question crosses the uplink,
    so a day the uplink was down explains it. Nothing is to be done once a
    second run is silent.

    **In every other case, inspect `kluster-ddns` and force a fresh
    reconcile**, on the device:

        systemctl status kluster-ddns.service --no-pager
        journalctl -u kluster-ddns -n 50 --no-pager

    What the journal says decides:
    -   **No error, steady state**: the record was changed, duplicated,
        proxied, or deleted out of band in Cloudflare (the daemon caches
        its last confirmed writes and makes zero steady-state API calls,
        §4.2 rule 9). Restart the unit so it re-lists Cloudflare and
        repairs the record in place (updating with `PUT`, resetting
        `proxied: false` and TTL 300, and deleting duplicates):

            systemctl restart kluster-ddns.service
            journalctl -u kluster-ddns -n 30 --no-pager

    -   **`HTTP 401`, `HTTP 403`, or `Cloudflare zone ... not found`**:
        Cloudflare refused the token, or it lost access to `ucw.phd`. Mint
        it again with `credentials derived cloudflare-gateway-dyndns mint`,
        land the stack file, and approve `up-physical`. Delivering the new
        `/data/custom/ddns/cloudflare.token` runs its hook and restarts
        `kluster-ddns.service` onto the new token.
    -   **`HTTP 429`, `HTTP 5xx`, or transport error**: Cloudflare or the
        uplink was unreachable; `kluster-ddns` retries automatically with
        capped exponential delays (`30 -> 60 -> 120 -> 300 s`) and
        re-lists Cloudflare before each retry. Verify it recovered once
        connectivity is back.
    -   **Unit inactive or missing files**: check
        `/data/custom/ddns/config.json`, `/data/custom/ddns/cloudflare.token`,
        and `/data/custom/bin/kluster-ddns`. Run `up-physical` (or
        `pulumi up --refresh`) if any delivered file is missing.

    Then run `gateway-health` again after ten minutes, which outlasts the
    five-minute TTL that resolvers cache the record for. If it had reported
    no address, wait half an hour, which is how long the zone has a
    resolver cache the lack of one.
-   **Sony's names not served** — trigger: `gateway-health` reports
    `sony-list` with what `curl` said (§1.6, reading 15). The resolvers
    keep the list they fetched last, so nothing is unblocked, and what is
    missing is only a name added since. One such finding is a source or an
    uplink that was away for a minute, and nothing is to be done once the
    next run is silent. A resolver that has no list yet, as one set up
    afresh, refuses to add it meanwhile: the run of `dns` that sets it up
    fails with `Couldn't fetch filter from URL`, and is run again once the
    list is served, without `--refresh` where the login rotates (step 2 of
    "A resolver's login rotated, or its account lost" above). Until that
    run passes, such a resolver answers the home's names, and lacks this
    list alone (declarative/dns.md §3). Where the finding repeats, the
    status that `curl` quotes says where to look:

    -   **`502`**: the source sent a file, and `playstation.net` is not in
        it. The list has another form than the proxy reads, which the
        template in `Caddyfile.j2` then follows, or the category lost the
        name.
    -   **`500`**: anything else that went wrong on the way. The proxy's
        journal has it, `journalctl -u systemd-nspawn@caddy.service` on
        the device, and where the request for the list had a status, that
        stands there as `http` and the status:
        -   **`http 403` or `http 429`**: the hour's requests of the
            home's address are spent (§1.7), and something at home spends
            them, since the list takes a few a day.
        -   **`http 404`**: the repository, its branch or the file is
            gone.
        -   **`http 502`**: the proxy could not reach GitHub, so the
            uplink or GitHub was away.
        -   **No status**: what stands at the path is no file, as where
            the repository moved and GitHub answers `301`.
    -   **No status at all**: the proxy did not answer the device.

    This asks the source as the proxy asks it, from the homelab host:

        curl -sS -A kluster-gateway -H 'Accept: application/vnd.github+json' -w '\n%{http_code}\n' \
          'https://api.github.com/repos/MetaCubeX/meta-rules-dat/contents/geo/geosite/sony.list?ref=meta' | tail -c 300

    A source that moved or is gone is followed in `SONY_SOURCE_HOST` and
    `SONY_SOURCE_URI` of `kluster.components.gateway.container`, to a flat
    copy of the same category that GitHub's API serves.
-   **The WAN port lost carrier** — trigger: `gateway-health` reports
    a `link down` of the WAN port, `eth8`, in the window §1.6 reading 11
    covers, with each loss's time in UTC, or a kernel's log it could not
    read back to the run before. A loss is in the findings of each run
    whose window holds it, two or three of them, so a time already
    answered is no new loss. On each loss the gateway removes the WAN's
    address and default route and the delegated prefix, from the WAN and
    from every bridge the prefix numbers, and empties its connection
    tracking about two seconds later. So every connection across the uplink is cut, the
    worker's to the API servers among them, and the uplink stays down
    until the carrier is back and the DHCP client holds its lease again.
    The finding says the port lost its link, not which end of the link
    dropped it:
    -   **A restart of the gateway itself** is ruled out first. The port
        can lose its carrier several times in the first minutes after the
        device starts, and a loss there is the restart's: neither the
        modem nor the cable is read for it. `uptime -s` on the device
        gives the start in its local time, where the finding's times are
        UTC. A restart nobody asked for is then what is left to answer.
    -   **The modem's event log, at the finding's times**, tells the two
        ends apart. A reboot or a resync of the cable link there puts the
        cause on the provider's side, which the provider answers. A quiet
        log puts it on the Ethernet link between the modem and the
        gateway. The finding's times are UTC, and the device's own
        `kern.log` writes them at its offset.
    -   **The Ethernet link** is answered by replacing the patch cable
        between the modem and the gateway. The port negotiates 2.5 Gb/s,
        as `ethtool eth8` reads on the device. Fixing it at 1 Gb/s full
        duplex in the console takes the 2.5 Gb/s signalling off the link,
        and caps the uplink at 1 Gb/s, below the plan wherever the plan is
        faster, as the site's is. So it is a diagnostic rather than a
        remedy: losses that stop under it put the fault in that signalling
        over the cable or the ports, and the port goes back to negotiating
        once the link is answered. No stack declares the port's link
        settings, so the console holds that one.
    -   **The kernel's log missing**: the firmware's syslog no longer
        writes the kernel's messages to that file. `grep -l 'kernel:'
        /var/log/*` names the file that holds them now, and `KERNEL_LOG`
        follows it.
    -   **`zstd -cdf` failed on a file of the log**, which is then read
        only as far as it decompressed. `command -v zstd` on the
        device says whether the tool is there. Without `zstd` no file is
        read, and the firmware no longer ships it. The package set does
        not hold it: it is added there, as `rsync` is
        (`BACKUP_PULL_PACKAGES`, §1.2), and the `physical` push that
        follows installs it. A rotated file that is damaged is read by
        hand as far as it goes, with `zstd -cdf`, and moved out of
        `/var/log`, which clears the finding.
    -   **A file of the log that starts with no time `date` can read**,
        named by the finding, was not read where it is in a form
        `zstd -cdf` does not know. `grep compress
        /etc/logrotate.d/syslog-ng` on the device names what the
        firmware's rotation compresses with, and the reading's command
        follows it. A file that is text has another stamp ahead of its
        lines, and the reading of the time follows that.
    -   **The kernel's log starting too late**, or with no time in any
        file: `ls -l --time-style=full-iso /var/log/kern.log*` lists
        its files, and tells two cases apart. The time between the run
        before and the log's start is read from the uplink's own record
        in either, which can leave out a loss of some seconds.
        -   **A log begun anew**, with no rotated file beside it, as a
            firmware update leaves it (§1.2, `/var` is wiped), clears by
            itself once the log is older than the most time between
            two runs, so it is in one or two runs' findings.
        -   **A rotation that keeps less than that** repeats the finding.
            The log is shortest right after it rotates, when it holds the
            rotated files alone, from the oldest one's first line on. The
            finding ends once the most time between two runs is less than
            that: more `OnCalendar=` times in `check-gateway.timer` in
            homelab-ops, and then `CHECK_SPACING` here moved to what the
            new schedule makes it, which a `physical` push delivers.
        -   **A rotation that keeps no file** has no cure in the timer,
            since the log then holds nothing right after it rotates,
            however often the check runs. Its cure is the rotation: one
            that keeps a file, which is the firmware's setting and takes
            a file of this program's to change (§1.2). Until then the
            finding stands, and says that the time before the log's start
            is unread.

    How long a loss kept the uplink down is in the device's own record,
    "The uplink's own record of a window" above, where the controller
    counted the loss: one of some seconds can have no row there. That
    entry also has the reading for a loss of the uplink in which the
    port kept its carrier.
    The finding clears on the first run whose window holds no loss.
-   **A release offered to the gateway** — trigger: `gateway-health`
    reports `unifi-os` as offered a release that is not the one the
    device runs (§1.6, reading 12). The console installs nothing by
    itself, so the offer waits until a person answers it, and the
    finding is in every daily mail until then:
    -   **Take it**, by the runbook of
        [operations.md](../operations.md) §2.10. The finding ends once
        the device runs the release.
    -   **Pass it over**, for a release known to do harm here or one a
        later release is awaited for. A pull request adds the release
        to `DEFERRED` in `kluster.components.gateway`, as the finding
        quotes it, with the reason in a comment beside it, and the
        finding ends with the `physical` deploy that delivers the
        program. The next release is another string, and is reported.
-   **The console's offer unreadable** — trigger: `gateway-health`
    reports that it could not read what the console is offered (§1.6,
    reading 12), and says what failed. Until it reads again, the
    console's Updates page (Settings → Control Plane → Updates) is read
    by hand for an offer. Where the finding is a file that is missing,
    of another shape or with none of the keys, the page is read for the
    three settings of reading 13 as well, which were not read either:
    `gateway-health --state` reports such a file by this finding alone.
    The finding tells the cases apart:
    -   **A record too old, or ahead of the clock**: the console has
        stopped asking for releases, or one of the two clocks is wrong.
        `date` on the device is read first. The console's log of its
        checks, `firmware.log`, says why a check did not fetch. Its
        directory is not yet read on this device, and
        `/data/unifi-core/logs/` is where it is expected. This prints
        where it is:

            ssh gw 'find /data/unifi-core -name firmware.log'

    -   **A file missing, a key missing or in another form, or a line it
        does not know**: a release moved the record or reshaped it, and
        the reading follows it. A file with none of the keys that the
        next run reads was read while the console wrote it. This prints the file's shape alone, the
        keys with every value left out. The file holds a token, so it is
        not printed whole:

            ssh gw 'sed -E "s/^( *(- )?[A-Za-z0-9_-]+:)( .*)?$/\1/; t; s/[^ ].*/.../" /data/unifi-core/config/firmware.yaml'

        `FIRMWARE_RECORD`, the keys beside it and the template
        `gateway-health.j2` follow what it shows.
    -   **`/usr/lib/version` empty**: a release names itself elsewhere,
        and `FIRMWARE_INSTALLED` follows it.
-   **The console's update settings moved** — trigger: `gateway-health`
    reports `console-updates` with a key that is not as declared (§1.6,
    reading 13). With a schedule set, the console installs a release at
    an hour nobody chose, which takes the home network down while the
    device boots. So the settings are set back first, on the console's
    Updates page (Settings → Control Plane → Updates): the auto-update
    of UniFi OS off, the channel Official, and an update of UniFi OS
    updating no application with it. What the page calls that last one
    is not yet read. Then what moved them is found, a person or a
    release: the same `firmware.log` as in the entry above says at each
    start of the console whether an update is scheduled. `gateway-health
    --state` prints nothing for `console-updates` once they are back. A
    key the console no longer writes is a release that reshaped the
    file, and is answered as "The console's offer unreadable".
-   **The homelab member reads `RELAY`** — trigger: `ci-physical`'s
    join or at-failure reading lists `Aetf-Arch-Homelab=RELAY`. The
    member's direct path is §4.2 rule 8's mapping, and the readings
    tell where it broke, in order:
    -   **No mapping.** Neither the console's UPnP leases nor
        `iptables -t nat -S MINIUPNPD` on the device hold a DNAT of UDP
        `conventions.overlay.HOMELAB_PORT` to `HOMELAB_HOST`'s address
        and port, and `conntrack` holds no entry from the runner's
        address to the WAN address at that port. The mapping had
        lapsed, and the host's daemon still pushed its address, so the
        runner's packet met the WAN drop. A lapse heals within a
        renewal period, 300 s; one that outlasts it is a refusal or a
        service that stopped. A `miniupnpd` that does not run is the
        controller's provisioning log's to explain, an opted-in network
        or the WAN missing. One that runs logs the request it refused,
        on secure mode or on port 0, the one port its access list
        denies (§4.1). A diff on the
        UPnP block in the weekly drift run's refreshed preview is a
        console change to the site's switches, which `pulumi up
        --refresh` puts back (framework/ci.md §3.2), and a server LAN that
        no longer opts in is `gateway-health`'s finding, "UPnP answers
        other networks than rule 8 names". A
        daemon that answers points at the host: `ss -lunp` there shows
        `zerotier-one` on both its ports, `HOMELAB_PORT` among them.
    -   **A mapping on another port.** Another device on the server LAN
        held `HOMELAB_PORT` at the WAN address, and the lease list names
        it. The mapping works on a port no reader names, so the finding
        is against `HOMELAB_PORT`'s value.
    -   **The mapping held, and `conntrack` holds the runner's entry**, to
        the WAN address at `HOMELAB_PORT` and translated to the host. The
        mapping admitted the packet and the direct path was still not
        chosen: the cause is past the NAT, in the filter's admission of
        the mapped packet, the uplink or the daemon.
    -   **The mapping held, and no entry from the runner.** The runner
        never learned the mapped address. The host's daemon pushes it on
        its 30 s bind refresh, so a join in the first seconds after the
        daemon started can miss it. Or the runner's first packets never
        reached the host, since the gateway no longer held the host's
        flow to the root they came by (§2.6): then `sysctl
        net.netfilter.nf_conntrack_udp_timeout
        net.netfilter.nf_conntrack_udp_timeout_stream` on the device does
        not read §4.2 rule 13's number twice, or the gateway had
        restarted within the last 225 s.
-   **The gateway's table of flows fills** — trigger: connections from
    the home fail at random, old ones going on, and the device's kernel
    log says `nf_conntrack: table full, dropping packet`. Nothing reports
    it before that. A full table first drops flows that no stream has
    formed on, and then refuses new ones.

    **A session on the device comes first, and it is one more new flow.**
    A session already open goes on, since its flow is established.
    A new one is tried until it gets in, and then kept open for all that
    follows:

    ```sh
    until ssh -o ConnectTimeout=5 gw; do sleep 1; done
    ```

    It ends with `exit 0`; any other end opens the next one. Where none gets in, a restart of the gateway empties the table: from
    a page of the console that is still open, and by its power as the
    last resort.

    In the session, room is made at once by a larger table. It holds
    until the next restart, takes some 320 bytes a flow, 42 MB when full,
    and has not been tried on the device:

    ```sh
    sysctl -w net.netfilter.nf_conntrack_max=131072
    ```

    Then what fills it, by protocol and by device:

    ```sh
    dmesg | grep -c 'nf_conntrack: table full'
    sysctl net.netfilter.nf_conntrack_count
    { ip neigh; for f in ipv4 ipv6; do conntrack -L -f $f 2>/dev/null; done; } |
      awk '$4 == "lladdr" { mac[$1] = $5; next }
        match($0, /src=[^ ]+/) { a = substr($0, RSTART + 4, RLENGTH - 4)
          all[$1]++; n[$1 " " (a in mac ? mac[a] : a)]++ }
        END { for (p in all) print all[p], p, "in all"
          for (k in n) print n[k], k }' | sort -rn | head -20
    ```

    The lines `in all` are each protocol's flows, and the others a
    device's, by its MAC address, since one device has several IPv6
    addresses. An address the device no longer lists as a neighbor stands
    for itself.
    -   **UDP is not most of it.** §4.2 rule 13 is not the cause, and its
        number stays. The device with the most flows is stopped, or what
        it runs is. An established TCP flow that nobody closes stays for
        7,440 s.
    -   **UDP is most of it, and one device holds most of that.** It is
        stopped, or what it runs is, a client that asks many peers at
        once being the usual one, and its flows are gone 300 s later.
    -   **UDP is most of it, and no device stands out.** The home has
        outgrown rule 13's number, and that rule's way back is taken,
        which brings back §2.6's wait. Until it is applied, this does the
        same on the device, for each flow made or used after it, until
        the controller next writes its settings:

        ```sh
        sysctl -w net.netfilter.nf_conntrack_udp_timeout=30 net.netfilter.nf_conntrack_udp_timeout_stream=180
        ```

## 4. Firewall target state

The as-designed panorama of the UDM firewall. The individual rules
were decided in their owning docs (architecture.md §3.4/§3.5, audit
M2, workloads.md §4); this section is the one place that holds the
complete set and the zone-matrix target state.

### 4.1 Ground truth, as read off the device

Each item names when it was read. 2026-12-24 and 2026-12-26 are UniFi OS
6.0.19 with Network 11.1.61. Where an item says that a connection from the
WAN is dropped, that is read off the rules. One drop was tried from
outside, on 2026-12-26: TCP 443 at the home's IPv4 address and at the
worker's global one, which nothing opened then. Both arrived on `eth8`,
so the internet provider passes the port in either family, and both timed
out.

-   The UBIOS zone firewall classifies forwarded traffic by **ingress
    interface, then destination ipset**, not by interface pairs (read
    2026-12-24).
-   All three pre-existing VLANs — br0 (server LAN `192.168.80.0/24`,
    the homelab host), br2 (IoT `192.168.90.0/24`, HAOS lives here), br5
    (containers `10.0.5.0/24`) — sit in the **LAN zone**, and LAN→LAN is
    an unconditional predefined ACCEPT: **zero inter-VLAN isolation
    today** (read 2026-12-24). What stands ahead of it is two allows of
    the operator's own and the census's refusal of one device's DNS
    (§4.2 rule 12). This is a recorded dependency-in-force, not an
    endorsement (§4.3 is the plan to change it). The cluster VLAN (§1)
    does not join them: it is created in a zone of its own, which is the
    entire reason it is a separate network (§4.2).
-   The `lan` pool `192.168.71.0/24` (+ ULA /64) is deliberately
    never a network object (it would fight the BGP /32s,
    architecture.md §3.4), so it sits in no zone ipset: pool-bound
    traffic falls through to the **LAN→WAN chain** (ACCEPT, read
    2026-12-24) and inherits any WAN-side machinery. Bootstrap
    verification: no NAT or content-filter interference on the LAN→pool
    path. Intrusion prevention does not go by that chain: it inspects
    what a device of the server LAN or the IoT VLAN sends to a pool
    address (§4.4). Any rule naming the pool must use address groups —
    forever.
-   **The overlay's traffic meets the zone firewall by the interface it
    enters on.** No zone holds the overlay's interface (`zt*`), and the
    overlay's addresses are no network object, so no zone's set holds
    them either. Direction by direction:
    -   **In from the overlay**, toward the internet or a home subnet:
        **no zone policy.** `UBIOS_FORWARD_IN_USER` dispatches by
        ingress interface alone, `-i eth8|eth9|br0|br2|br5|br7`, and
        `FORWARD`'s policy is `ACCEPT`, so the packet is forwarded with
        nothing of the zone firewall on it (read in both families on
        2026-12-24). The Central flow rules (§2.3) are the only policy
        on this direction. That is what carries the tunnel's traffic
        (§2.2) to every home subnet and to the uplink with nothing
        added.
    -   **In from the WAN, toward an overlay address: External →
        External.** `UBIOS_WAN_IN_USER` dispatches a destination in no
        zone's set to `UBIOS_WAN_WAN_USER`, which holds, in order, a
        `RELATED,ESTABLISHED` accept, an `INVALID` drop and a drop. So a
        reply to a connection an overlay member opened is admitted, and
        a connection the internet opens toward an overlay address is
        dropped. The chain holds no custom policy: the drop is the
        controller's predefined tail, which no row of §4.2 declares. The
        dispatch and the chain were read in both families on 2026-12-24.
        No zone's set holds an address of `10.144.0.0/16`, and none
        holds the whole delegated prefix: each bridge's /64 of it is in
        a set of its own, `UBIOS_ALL_NETv6_br{0,2,5,7}`. An IPv4 reply
        reaches `FORWARD` already translated back to the member's
        address (the masquerade, next item).
    -   **In from a home bridge, toward an overlay address** — a home
        host's connection to an overlay member, and every reply to one a
        member opened into the home: **the source zone's pair toward
        External**, by the destination-set classification the pool's
        traffic takes. From the LAN zone that is the LAN→WAN chain,
        which ends on an unconditional ACCEPT, with an `INVALID` drop
        ahead of it. The census's rows on that pair come first, and
        §4.2 rule 11 is the one about the overlay: it admits the reply
        and refuses the new connection. From the cluster zone it is
        §4.2 rule 2's allow, unconditional and first in its chain. Both
        chains were read in both families on 2026-12-24. A packet to the
        gateway's own overlay address is delivered and not forwarded, so
        it meets the source zone's pair toward Gateway instead.
-   **UBIOS masquerades by outgoing interface** (read 2026-12-24,
    `iptables -t nat -S`): `UBIOS_POSTROUTING_USER_HOOK` holds, for each
    WAN interface, `-o eth8 -m set ! --match-set UBIOS_ALL_ADDRv4_eth8
    src … -j MASQUERADE` and the same for `eth9`. Every source leaving a
    WAN interface that is not that interface's own address is
    masqueraded, so the tunnel's traffic from `10.144.0.0/16` reaches
    the internet with no rule of this program's.
-   **From the WAN toward a home network, a new connection is dropped,
    in both families.** `UBIOS_FORWARD_IN_USER` hands what enters on
    `eth8` or `eth9` to `UBIOS_WAN_IN_USER`, which dispatches by the set
    the destination is in:
    -   **The server LAN, the IoT VLAN and the container VLAN** share
        `UBIOS_WAN_LAN_USER`. `UBIOS_LAN_subnets` leads there, with
        their IPv4 subnets and ULA /64s, and in IPv6 so do
        `UBIOS_ALL_NETv6_br0`, `UBIOS_ALL_NETv6_br2` and
        `UBIOS_ALL_NETv6_br5`, each with its bridge's /64 of the
        delegated prefix. The chain accepts `RELATED,ESTABLISHED`, drops
        `INVALID` and then drops everything. Those are the controller's
        predefined policies on `External → Internal`. Ahead of them stand
        the ways in to a host's ssh, §4.2 rule 10: in IPv6 the census's
        allow, and in IPv4 the one the controller adds for each forward.
    -   **The cluster VLAN** has `UBIOS_WAN_CUSTOM1_USER`, by
        `UBIOS_CUSTOM1_subnets` and `UBIOS_ALL_NETv6_br7`. It holds the
        same rules, and ahead of them in IPv6 the allows of §4.2 rules 5
        and 9, and in IPv4 the one the controller adds for each forward
        there.
    -   **An address in no zone's set**, the `lan` pool's among them, has
        `UBIOS_WAN_WAN_USER`, which drops a new connection too (the
        overlay item above).

    **What stands ahead of these chains is the port-mapping daemon's**
    (next item but one): what enters on `eth8` passes its accepts first,
    and each names one address, one transport and one port. So a device
    of the server LAN can open ports of its own address to the internet,
    as many as it asks for (§4.2 rule 8), its global IPv6 address
    included.

    `FORWARD`'s policy is `ACCEPT`, so these drops are the whole of the
    control, and they stand on what enters by `eth8` and `eth9`. The
    rules were read on 2026-12-24.
-   **From the WAN to the gateway itself, the controller's chain admits
    only replies, and the census adds ZeroTier's UDP.**
    `UBIOS_WAN_LOCAL_USER`, the chain for traffic from the WAN to the
    device's own addresses, accepts `RELATED,ESTABLISHED` and drops
    every `NEW` packet, in both families, the IPv6 chain also admitting
    neighbor discovery and the DHCPv6 client. It held no custom rule
    before the census's, read on 2026-11-22. The other direction, the
    device's own traffic toward the WAN, is `UBIOS_LOCAL_WAN_USER`,
    which ends in an unconditional `ACCEPT` in both families. The
    device's IPv4 `nat` table holds no DNAT but the DNS redirects, the
    port-mapping daemon's, an item below, and those of the census's
    forwards (§4.2 rules 6, 9 and 10).
    The gateway's ZeroTier member runs in the device's own network
    namespace and holds the WAN address itself, and §4.2 rule 7 is the
    `External → Gateway` allow of UDP to the one port its daemon binds,
    ahead of that drop. So it takes unsolicited ZeroTier packets on that
    port, and the drop answers everything else, the daemon's control API
    on TCP at the same number included. The allow lands first in
    `UBIOS_WAN_LOCAL_USER` in both families, ahead of the
    `RELATED,ESTABLISHED` accept, as a `-p udp` match on a port set.
    The chains and the `nat` table were read on 2026-12-24, where the
    member runs on 2026-11-22, and the port its daemon binds and the
    set's one member, both `UDM_PORT`, on 2026-11-25.
-   **The port-mapping daemon listens on the server LAN's bridge, and
    its access list denies port 0 alone.** §4.2 rule 8's UPnP and
    NAT-PMP service answers the server LAN through the device's
    port-mapping daemon, `miniupnpd`. Its configuration,
    `/run/miniupnpd.conf`, is the controller's: UPnP, NAT-PMP and
    secure mode on, `ext_ifname=eth8`, and one
    `listening_ip`, `br0`, the server LAN's bridge. An opted-in network
    is a listening interface of the daemon. Its access list is two
    `deny` lines on the server LAN's subnet, one for external port 0
    and one for internal port 0, and no line allows a subnet, so a
    request on any other port passes it. For each mapping a device on
    `br0` asks for, the daemon adds a DNAT, a masquerade of the
    device's flows from the mapped port (`MINIUPNPD-POSTROUTING`), and
    a filter admission, in `MINIUPNPD` chains of its own, and records
    the lease in `/run/upnp.leases`. The filter chain is hooked from
    `UBIOS_FORWARD_JUMP` as `-i eth8 ! -o eth8`, so it admits what
    arrives from the WAN. `ip6tables` holds a `MINIUPNPD` chain hooked
    the same way, which holds the pinholes a server-LAN device asks
    for. Read on 2026-12-24, but for `ext_ifname` and the lease file,
    read on 2026-11-26. On that first date the IPv6 chain held a pinhole
    for qbittorrent's peer port toward the homelab host, which the legacy
    client asks for while it runs there. The census's own allow (§4.2
    rule 5) is toward the cluster zone, so the two stand side by side,
    and neither changes what the other admits. The legacy one goes with that client's stop
    (cluster/migration.md §2, Wave D): the client asks for it an hour at
    a time and gives it back as it exits, so one it fails to give back
    lapses.
-   **From the cluster zone to the gateway itself, the zone policy
    admits every packet.** `INPUT` first passes every packet through two
    firmware chains that are no zone policy: `ALIEN`, which drops a
    source in the firmware's `ALIEN` set (`ALIEN6` for IPv6) less its
    whitelists, and `UBIOS_DNS_PBR_JUMP`, which drops DNS to the device
    on packets carrying one firewall mark and accepts packets carrying
    another to port 20201. Then `UBIOS_INPUT_USER_HOOK` dispatches by
    ingress interface alone and sends `-i br7` to
    `UBIOS_CUSTOM1_LOCAL_USER`. That chain holds, in order, an mDNS
    accept, a log rule for new connections and an unconditional accept,
    the controller's predefined `Allow All Traffic` on the cluster zone
    → `Gateway` pair; it holds no state match and no `INVALID` drop. So
    traffic that enters on the cluster VLAN reaches the controller's leg
    there, and every other service the device answers on, with no rule
    of this program's. The worker's BGP session rests on it (§1.3).
    Neither end is passive, and the session read was the worker's
    connection to the gateway's port 179; whichever end opens it, every
    segment that reaches the gateway enters on `br7`, and the chain,
    with no state match, admits it by that last rule. No
    pair of the census is that pair (§4.2), so a change to its policy
    shows in no `physical` preview, and in no finding of
    `gateway-health`, which reads the session's configuration and not
    its state (§1.6). A change that cut the path would show as the
    session down, and with it the gateway's routes to the `lan` pool,
    which the session carries. The chains were read in both families on
    2026-12-24, and the session on 2026-11-25, UniFi OS 6.0.17.

### 4.2 Declared-objects census

The complete set — every controller-side object and rule the design
calls for but intrusion prevention's settings, which are the console's
(§4.4), all declared in the `physical` stack, via the bridged
filipowm/unifi provider and, for each pair's order and for the site's
BGP configuration, a dynamic resource of this repository's own (auth
discipline: dedicated local admin + API key, throttled retries —
declarative/physical.md §4).

**Beside it, one observation that is not a controller object: the
site's delegated prefix.** The stack exports it as `delegated_prefix`
for `drill` and site-level consumers, and the ISP decides it and moves
it, so the run reads it instead of holding it; a routine prefix
rotation requires no deploy because the external IPv6 allows (§4.2
rules 5, 9 and 10), `kluster-ddns`, `worker-gua-sync`, and
`gateway-health` all follow the live prefix on their own.
The controller reports only the per-network /64s, with no field that
carries the delegated prefix or its length (read 2026-11-15, Network
10.6.109); the device's DHCPv6 client holds both, in
`/data/udapi-config/pd.leases`. So `Gateway` reads that file on every
preview and every update, over the device's own SSH
session with the transport's read verb alone, through
`kluster.providers.pd_lease`, a dynamic resource that writes nothing
and makes its observation in `check`: a prefix the ISP moved is a diff
a plain preview shows, with no refresh, without rewriting any file on
the device. A missing file, a lease with no
line for `eth8`, and a line of a shape the parser does not know refuse
the run by name, with the path and the line number. The lease is
internal to UBIOS, and its format is an observation read on UniFi OS
6.0.19 with Network 11.1.61: one line per bridge on the prefix,
`<wan> <bridge> <delegated prefix> <the bridge's /64> <lifetime>
<lifetime>`, single spaces, the two lifetimes absolute expiries in
milliseconds and equal on every line read. The read is a workaround
layer that comes out whole once a controller field carries the held
prefix with its length (declarative/physical.md §6). What leaves it is
the prefix and the sorted /64s the site's networks hold on it.

**What the controller takes, refuses or predefines is a reading of one
release of it**, and is owed again when the first number of the Network
application's release moves. [operations.md](../operations.md) §2.10,
step 12, says how each is read. One that takes a write is left out of
its window where a change in it shows without one, and says so below;
it keeps its date. A date before 2026-12-15 with no release beside it is
of Network 10.6.

**Two address populations, two control planes.** The distinction runs
through every rule below, and the two are policed by different
machinery:

-   **The node subnet — VLAN 7 / `192.168.70.0/24` (§1) — *is* the
    cluster zone.** It is a network object, and it is placed in a **zone
    of its own** instead of joining the three networks in the LAN zone.
    That placement is what the VLAN is *for*: inside the LAN zone,
    whatever is to be kept from a node takes a row of its own ahead of
    the unconditional ACCEPT that LAN→LAN ends on (§4.1), and what no
    row names reaches it. A node in its own zone has an editable policy
    on every direction it talks in, from the home on a pair that ends on
    a block, and every later tightening is then a previewed diff rather
    than a re-architecture. What lives on it: Talos apid, the kubelet,
    the BGP session on 179, the worker's GUA. Routine paths deliberately
    do not cross the UDM into it — `talosctl` rides the NLB, home-side
    management rides the overlay, host↔worker NFS rides the on-box
    `kvmbr1` leg, the peer-port forward is WAN-side — so the zone matrix
    governs the exceptional traffic, not the working traffic.
-   **The service VIP pool — `192.168.71.0/24` + ULA — is never a
    zone**, because it is deliberately never a network object (§4.1).
    Pool-bound traffic falls through the LAN→WAN chain, and the only
    thing that can police it is a destination address-group rule,
    which is exactly what rule 1 below is.

**The cluster network object is a routed LAN the gateway holds an
address on**, the controller's `corporate` purpose. `vlan-only`
describes a VLAN the gateway does not terminate, which would leave the
nodes without the default route, the BGP peer and the zone that are the
reason for the VLAN. The network's addressing is the gateway's own
address with the prefix, which is how the controller spells a network's
subnet and gateway in one field. It serves no DHCP, since every node
states its own address in its machine configuration and a lease would be
a second opinion about a constant. Its IPv6 is the delegated prefix with
router advertisements on and no DHCPv6, since the worker forms its GUA
by SLAAC from what the network advertises; no prefix id is declared
(§1). It states the range `::2` to `::7d1`, the bounds the controller
gives every network on the site: the controller refuses a delegated
network without a range (`api.err.InvalidIpv6Addr`, read 2026-11-05),
though nothing leases from it. Its multicast DNS field is declared on:
the controller derives it from the site's reflector setting, which is on
for every network, so off is ignored (read 2026-11-05) and would be
planned again on every run. Neither is read again after a release. An
attempt at the first that the controller took would be a live VLAN, and
one at the second is an edit of the cluster VLAN itself, while the
declared network has its range and its field on, and a refreshed preview
shows either one moved.

**The zone's membership is stated from the network's end alone.** The
controller's API and the provider have a field for the association at
either end, and two ends managing it fight. The controller took it from
the network's (read 2026-11-05); no reading of a write from the zone's
is on record, and none is owed after a release, since the attempt edits
the zone the cluster's policies hang on. It reports the association from
both ends (read 2026-11-15, Network 10.6.109), so a refresh reads the
network back into the zone's `networks`, which the provider plans as an
empty list wherever it is unset and sends whole on every write of the
zone. So the zone ignores changes to `networks`: its diff leaves the
list alone, and an update it does take sends the list its state holds,
which is the membership once a refresh has read it.

**"Open only what is served" is the pool's design already — but per
source population, not globally.** The IoT VLAN gets enumeration; the
trusted VLANs keep open access, because the pool VIPs are precisely
what the home is meant to reach — jellyfin *and* the admin UIs, from
personal machines. A global per-VIP enumeration would sever the
operator's own access and buys nothing rule 1 does not already buy
against the least-trusted population. Per-VIP enumeration for other
source VLANs stays available later as an adoption-triggered diff, the
same treatment as §4.3 phase 2.

Then the rules. Every zone pair that carries a policy, but one, also carries a
**`ZonePolicyOrder`**: a policy whose position is whatever creation
happened to produce is a policy the design does not own, and on a pair
holding both a drop and an allow the position *is* the rule. **A pair's
policies are also made in that order**, each waiting for the one ahead
of it. The controller ranks a new policy behind the pair's other custom
ones (read on Internal → External on 2026-11-05, Aetf/kluster-ops#709),
so until the order is written a pair's rank is the order its policies
were made in, and a run that stops in between has made no drop or
refusal without the allow in front of it. That is not read again after a
release: the order that follows reads the rank, and writes it where it
is not the declared one.

**One pair has a policy of the census's and no order: Internal →
Internal**, which carries the operator's own policies as well. It stays
the console's, as every pair does that the census does not order, and the
census has one row on it (rule 12). An order would refuse what stands
there, and the row needs no rank among it: it holds behind any policy
that admits nothing the row refuses. It has only to stand ahead of the
predefined policies, which is where the controller puts a new one, behind
the pair's other custom ones, and where an update leaves it (read in the
Network application's own code, 11.1.61). A shared pair holds one row,
since nothing would rank a second against the first, and `Pair` refuses
more. What an order would have shown is given up: a rank that somebody
changes in the console, or a hand policy that somebody widens, goes
unseen until the pair is read.

A pair is shared only where each of these holds, and its rule says so:

-   the operator has said that the policies made by hand stay in the
    console;
-   the census's one row there is a refusal or a drop;
-   no policy that stands there admits what it refuses;
-   the rule has the command that reads what stands ahead of it.

Otherwise, the hand policy becomes a row of the census or goes.

**A pair that the census orders holds no custom policy but the census's,
and one found there is drift.** The pair belongs to the census whole, so
a rule wanted on one is a row of the census in `physical`, whatever
traffic it is about, a rule about the home's own internet access
included, and a hand policy cannot narrow a census allow. A refresh
reports a foreign policy, so a refreshed preview proposes an update of
the pair's order, and the order refuses by name: the policy becomes a
census row or is deleted in the console. The order never adopts, moves
past or deletes it. What the census is in the middle of changing is no
drift: a replacement is created before its original is deleted, and a
dropped policy is deleted after the order that stopped naming it, so the
order carries a policy its previous list named behind the new list. Nor
is the `<name> (Return)` allow below, which the controller marks
predefined and ranks where the pair's predefined policies start (read
2026-11-05). The census's policies are the pair's first custom policies,
ahead of its predefined ones, and a refresh reports them when they are
not.

**The order is `kluster.providers.unifi_zone_policy_order`**, a dynamic
resource driving the controller's v2 API, rather than the bridged
`FirewallZonePolicyOrder`, on every pair the census orders. The controller takes a
pair's rank only as a batch naming every custom policy of the pair
(`Should include firewall policy in batch update`, read 2026-11-05,
Aetf/kluster-ops#709), and the bridged resource sends its declared list
alone, so it fails on the census's own edits. The order writes nothing
to a pair that stands in the declared rank, as one does whose new
policy ranks last, since each write may start an apply, which takes the
home's resolvers and the proxy off the network for some seconds. The
package's docstring states what removes it, and declarative/physical.md
§6 holds the tripwire.

**The site's BGP configuration is a census object**, the one the
session to the worker is (§1.3): `kluster.providers.unifi_bgp`'s
resource, declared by `SiteRouting`. A configuration the site holds
that differs from the declared one is refused by name rather than
adopted, and deleted in the console, while an identical one is taken as
created; an edit to the declared one on the
console's BGP page is drift, which a preview reports without a refresh
and an apply writes back.

**A census row that adopts a whole controller object declares the
fields it owns, and ignores every other input of the resource.** The
bridged resources are wholes: each write is a PUT of the whole
document, so a field left undeclared is not left alone but sent at
whatever the plan holds. The ignored list is the SDK's own input set
for the resource less the owned fields (`adopt` in
`components/gateway/unifi.py`), never written out by hand, so a field a
regenerated SDK adds is the console's from the start rather than a
field the next write zeroes. The owned fields include what the resource
requires to be stated, at the controller's value.

An input the provider refuses on the controller's version is neither
owned nor ignored. An ignored input reaches the provider as
configuration, at the value the import recorded, and the provider
fails the plan of a resource configured with an input it gates on a
version the controller is past. So each such input is named at its
adoption with its reason (`adopt`'s `refused`), and a new input a
regenerated SDK adds that the provider gates that way fails the plan by
name until it is named there. Today's is the settings'
`multicast_dns_enabled`, refused above controller 7.0, as the site's
is.

What the census does not own stays the console's (sources-of-truth.md
R6), and an update of the object writes it back at the values the
stack last read, since `physical`'s deploy runs without `--refresh`: a
console change to it since then is overwritten. The write is a PUT of
the whole object as the provider's client library models it. A key
the document holds that the library does not model is omitted, and a
key the library marshals without `omitempty` that no input sets goes
at its zero value, whatever the document holds. On the site's
settings no such key holds anything but zero, so a write clobbers
none. On the server LAN's network object five of them are
on, which is why rule 8 holds that object's one field in the console
instead. Rule 8's settings are the adopting row.

**A change that updates an adopted object is applied with a reading
of the object's controller document before and a diff after**, read-only
from the device's database, against an expected difference the pull
request states in its `## Live`: the difference between the document
and the body the pinned provider sends it, taken from a run of the
pinned engine and provider against a stand-in controller serving the
recorded document. Only the document shows what the whole-object write
changed beside the owned fields.

**The query names the fields whose values it prints, and never dumps a
document whole**, since a settings document can hold a key or a
password in clear. Every other field is printed by its name alone, so
one that appears or goes is seen as well, and it is read, once it is
known to be no secret, by naming it. Rule 8's document:

```sh
ssh gw 'runuser -u postgres -- psql -v ON_ERROR_STOP=1 -qXAt "port=5434 dbname=unifi-network options=-cdefault_transaction_read_only=on"' <<'SQL'
select f.key, case when f.key in (
    'broadcast_ping', 'dhcp_relay_agents_packets',
    'dhcp_relay_server_1', 'dhcp_relay_server_2',
    'dhcp_relay_server_3', 'dhcp_relay_server_4',
    'dhcp_relay_server_5', 'dhcpd_hostfile_update',
    'dhcpd_use_dnsmasq', 'dns_verification', 'dnsmasq_all_servers',
    'ftp_module', 'geo_ip_filtering_countries',
    'geo_ip_filtering_enabled', 'gre_module', 'h323_module',
    'icmp_timeout', 'lldp_enable_all', 'mdns_enabled', 'mss_clamp',
    'offload_accounting', 'offload_l2_blocking', 'offload_sch',
    'other_timeout', 'pptp_module', 'receive_redirects',
    'send_redirects', 'sip_module', 'syn_cookies',
    'tcp_close_timeout', 'tcp_close_wait_timeout',
    'tcp_established_timeout', 'tcp_fin_wait_timeout',
    'tcp_last_ack_timeout', 'tcp_syn_recv_timeout',
    'tcp_syn_sent_timeout', 'tcp_time_wait_timeout', 'tftp_module',
    'timeout_setting_preference', 'udp_other_timeout',
    'udp_stream_timeout', 'unbind_wan_monitors', 'upnp_enabled',
    'upnp_nat_pmp_enabled', 'upnp_secure_mode', 'upnp_wan_interface'
  ) then f.value::text else 'not named in this query' end
from config.setting s, jsonb_each(s.dynamic_part) f
where s.key = 'usg' order by f.key;
SQL
```

It prints a line for each field of the document, which is the row's
`dynamic_part`.

A difference beyond the expected one is a key the write clobbered: it
is restored from the first reading, in the console where the console shows the
key, and otherwise by a PUT of that key alone to the object's
endpoint, which the controller merges into the document. That is
upstream's report of a network object's endpoint
([filipowm/terraform-provider-unifi#201](https://github.com/filipowm/terraform-provider-unifi/issues/201)),
read on no release here, and only a repair rests on it. **So the reading
and the diff are taken again after a repair**, against the reading from
before the update: a controller that replaced the document has cleared
every other key, and the diff names them. The adoption is repaired
before anything else lands. Nothing in the census is
removed to undo it, since a dropped row of rule 8 writes nothing.

**A policy names the IoT VLAN by its network object, what no network
object holds through an address group, and a single host as a
literal.** The cluster VLAN needs none of these: it is alone in its
zone, and a policy names it by naming the zone.

The IoT VLAN is a source, and a device of it sends from any address it
holds. One of them is in the VLAN's /64 of the delegated prefix, which
the firmware assigns and a rotation moves (§1), and which a device
picks by itself toward a global address such as the worker's. The
site's address plan states the IPv4 subnet and the ULA /64 alone, so a
policy names the network, and the controller names the addresses. A
device can also stand behind another router on the VLAN, on a prefix that
is none of the network's. So the drops come from two kinds of source.

-   **The network object covers the VLAN's own prefixes**: its IPv4
    subnet, its ULA /64, its /64 of the delegated prefix, and
    link-local. What the controller matches is still an address. An IPv6
    policy sourced from a network is two rules (read in the Network
    application's own code, 11.1.61). One matches the subnets and
    aliases the network object states, the ULA /64 among them. The
    other, for a network on the delegated prefix, matches the set of the
    network's bridge, `UBIOS6ALL_NETv6_br2` for the IoT VLAN. The device
    fills that set itself: it held `fe80::/64`, the ULA /64 and the /64
    of the delegated prefix with no policy of the census naming it (read
    2026-12-25). So the drops hold for the global /64 with no run of
    `physical` naming it.
-   **An address group covers what the gateway routes onto the VLAN
    beyond them**, the prefixes of `conventions.IOT_VLAN.routed_v6`.
    There is one, the Thread mesh's, whose sensors and plugs are IoT
    devices like the rest: a unique-local /64 pinned on the border
    router that carries it. The gateway's static route to it is the
    controller's own, made from the border routers it sees on the IoT
    VLAN: its row has `managed_by` at `thread-route-manager`, and is the
    only one of the controller's static routes (read 2026-12-26). So no
    row of the census declares it. By that manager the route goes where
    the mesh does, though no change of prefix has been seen. The drops
    name the constant's prefix alone. So while that border router is
    away, and the mesh numbers itself by another's prefix, its devices
    pass the drops and are answered.
-   **A packet from any other address passes the drops**, as it would
    pass any match by address. It opens no connection while the gateway
    holds no route onto the VLAN but the ones to the prefixes above,
    since the reply then goes elsewhere. This prints the routes through
    another router on the VLAN, IPv4 and then IPv6, whether static or
    taken from a router advertisement:

    ```sh
    ssh gw 'for f in -4 -6; do ip $f route show table all dev br2 | grep " via "; done'
    ```

    It prints one line, to the prefix of `routed_v6`. Any other line, or
    that one to another prefix, is a prefix whose devices reach the nodes
    and the pool. A route that a person set is removed, and a prefix the
    mesh keeps goes into `routed_v6`, which has the census drop it in
    IPv6. Only a zone is matched by the interface a packet enters on,
    whatever its source, and the IoT VLAN shares the Internal zone
    (§4.3).
-   **A policy sourced from a network is of one family**, and `Policy`
    refuses one of both: the controller renders that one with the
    bridge's IPv6 set in the IPv4 rules too.
-   **The network is looked up by its recorded id**,
    `conventions.gateway.UNIFI_NETWORK_IOT_ID`, which is what a policy
    holds as well. A release that gives the controller's objects new ids
    fails the preview by name (operations.md §2.8).
-   **A network deleted in the console takes its policies with it.** The
    controller removes its id from their source and disables each one
    left with none (11.1.61), so the drops and the media allow it was
    the source of are off from then on, in both families, and making the
    network again does not turn them on. The preview fails by name only
    at the next merge or drift run. The run that records the new id
    writes each policy whole, `enabled` included, which turns them on.

The pool is no network object and never will be (§4.1), so a group pair
holds its IPv4 subnet and its ULA /64. Neither is the overlay's subnet,
which is one group, of IPv4, since the overlay assigns no IPv6 address
(§2.2). A zone policy's `ips` field holds
no subnet: it holds single addresses, and the pinned provider validates
each entry as one IPv4 or IPv6 address and refuses a CIDR at preview, as
the controller's own field specification, which the provider's client
library is generated from, defines each entry as one address. A single
host is a literal on either side: the media VIP as a destination, Home
Assistant's address, from `conventions.site.HOME_ASSISTANT`, as a
source. `Policy` refuses a group or a literal whose family is not the
policy's own.

**A device to be held whatever address it takes is named by the MAC
address of each of its interfaces**, a `SiteDevice` each. A device forms
its IPv6 addresses by itself and may form new ones at any time, so none
of them names it. Such a policy may be of both families. The controller
gives the policy one set of its own, `policy_src_clients_<number>`, of
the type `mac`, and one rule that matches the set, of the policy's
family (read in the Network application's own code, 11.1.61). What the
device makes of that is read on the device (rule 12). The gateway sees a
device's own MAC only on a packet that comes to it from the device's own
network, so a device behind another router is not one to name so.

**An allow admits its return leg, and toward External and toward
Gateway the controller's own policy is that leg.** An allow sets
`auto_allow_return_traffic`, which has the controller add a
`<name> (Return)` allow on the reverse pair, unless it goes to External
or Gateway, or is a return leg itself. An allow to External — rule 1's,
rule 2's and rule 11's — sets nothing. The controller gives every other zone
a predefined `External → <zone>` policy, `Allow Return Traffic`, which
admits related and established traffic only, and it refuses the flag on
every pair whose destination is External — `Firewall policy create
respond traffic not allowed` — while it accepts it on every other pair
the census declares, read off the controller on 2026-11-05
(Aetf/kluster-ops#709). That is not read again after a release, since
an attempt the controller took would be one more policy in force: the
census sets no flag toward External, so a refusal that went away breaks
nothing, and a new one on another pair fails, by name, the run that
creates the policy. An allow to Gateway — rule 7's — sets nothing
either. Its reply is the device's own traffic toward the WAN, the chain
`UBIOS_LOCAL_WAN_USER`, which ends in an unconditional `ACCEPT` in both
families (§4.1): that is the controller's predefined
accept on Gateway → External, the reverse of rule 7's pair. An allow to
Gateway from another zone would need its own reverse pair read first. The
controller took the unflagged allow on External → Gateway as declared,
with no address on either side (read 2026-11-25, Aetf/kluster-ops#881),
which is not read again either, since the attempt opens the gateway to
the internet. The return leg of rule 2's allow and of rule 7's therefore
rests on policies the census does not declare, and so do the replies to
what the home itself opens toward the internet. Rule 1's does not: a reply from the
pool enters on the cluster VLAN's bridge, and rule 3 admits it. Nothing
in the program would notice one of those policies going away, since the
program neither declares nor reads them and a refresh compares only
what is declared. An absence would surface as dropped replies — the
nodes cut off from their off-site control plane, the home from the
internet, the gateway's overlay member from its peers — and not as a
diff. A return-only allow (rules 4 and 11) sets nothing either: it is a
return leg itself, and the controller stores the shape with the flag off
(read on rule 4's pair on 2026-11-05, Aetf/kluster-ops#714). The rule is `return_flag` in
`components/gateway/unifi.py`.

1.  **IoT → `lan` pool: default drop with two enumerated allows**
    (audit M2, amended 2026-08-24; ships with the cluster). The
    drop ranks behind both of them. **IoT → the media VIP, port 443** —
    the `media-gw` Gateway's dedicated `lan`-pool address
    (cluster-infra.md §2), which fronts the apps IoT devices
    legitimately consume (smart TVs and streamers → jellyfin, the
    first member). **Home Assistant → the whole pool, every
    protocol**: its integrations are how the home automates what the
    cluster's applications do, so its reach is a requirement of the
    design rather than a cost of any one application, and a VIP is
    reachable from it on the day a row lands there, raw or proxied.
    Its source is its own address, and both families follow its MAC,
    the one its domain's definition on the homelab host sets
    (homelab-host.md §4). The controller's fixed-IP reservation for the
    MAC holds the IPv4 address, through a reinstall. The ULA is the
    EUI-64 address the interface forms from the same MAC on the IoT
    VLAN's /64, and `conventions.site.HOME_ASSISTANT` declares the MAC
    and derives the ULA from it rather than stating the address, so the
    allow names an address only the MAC can move.
    **That rests on a setting of the host, outside this program**:
    Home Assistant's interface runs `addr-gen-mode eui64`, made with
    `ha network update <interface> --ipv6-method auto
    --ipv6-addr-gen-mode eui64 --ipv6-privacy disabled`, the interface
    being the one `ha network info` lists on the IoT VLAN. The method
    and the privacy setting are stated because Supervisor rebuilds the
    interface's whole IPv6 setting from the request, every key the
    request leaves out at its default: the default method is `static`,
    under which no address is formed, and the default privacy setting
    defers to the host's own default and then the kernel's, which may prefer a
    temporary address as the source of Home Assistant's connections, an
    address no allow names.
    The mode's default is a stable-privacy address, which hashes a
    secret key the host generated, and a reinstall leaves the mode at
    that default, so the setting is made again after one. Making it
    moves the address, so it is made in the sitting of the `physical`
    run whose preview shows the allow's IPv6 policy taking the derived
    address (gateway-cutover.md §5, step 5): whichever of the two lands
    alone leaves the IPv6 allow missing, silently, while IPv4 still
    answers. It holds when `ha network info` reports, on that
    interface, IPv6 privacy `disabled` and the address the convention
    derives:

    ```sh
    mise x uv -- uv run python -c 'from kluster import conventions as c; print(c.HOME_ASSISTANT.v6)'
    ```

    A different address means the interface does not form EUI-64
    addresses, or carries a MAC other than the one declared. Then
    the drop: IoT → the rest of the pool (admin UIs — immich,
    qbittorrent, grafana — stay unreachable from the rest of the
    LAN's least-trusted population). The media allow and the drop take the
    IoT VLAN's network object as their source, so a device that drop
    holds is let through to the media VIP whichever of its addresses it
    sends from. Home Assistant's allow takes its own address as a
    literal. Each of these comes in an IPv4 and an IPv6 policy. What the
    gateway routes onto the VLAN has a drop of its own, in IPv6 alone,
    and no allow: no recorded dependency has a device of the mesh open a
    connection to the cluster.

    **Home Assistant's allow names the two addresses it sends to the
    pool from**, its IPv4 address and its ULA. A pool address is an IPv4
    or a ULA one, and toward a ULA destination source selection prefers
    the ULA to a global address (RFC 6724, rule 6 of source address
    selection). A connection Home Assistant bound to its global address
    on purpose would meet the drop.

    A node's own address stays behind rule 4's drop for Home Assistant
    too. The one name that sends a home client to one is a row at the
    home site's front with no home side, which the trusted VLANs reach
    there (cluster/architecture.md §3.3) and which is for no device of
    the IoT VLAN.
    **The firewall names only the stable media VIP** (a
    `conventions` literal): which apps are IoT-reachable is decided
    at the Gateway layer — the names the media VIP answers are the
    rows of the exposure census whose `media` side is set
    (`conventions.routes`, declarative/dns.md §5), Home Assistant's
    `haos` and jellyfin's `tube` among them from their waves
    (cluster/migration.md §2) — so app membership changes never touch
    a firewall rule. *Correction on record*:
    audit M2's "recorded cross-VLAN dependencies all originate
    cluster→IoT" was wrong — TV/streamer → jellyfin is an
    IoT-originated dependency the census missed; a blanket drop
    would have severed it at jellyfin's migration wave.
    Ordered allow-then-drop, and all of them ahead of the pair's
    predefined ACCEPT, or the drop is never reached.
2.  **cluster zone → External: allow**, both families, every
    protocol. A zone the controller has just been told about is
    blocked to and from Internal and to new connections from
    External, but its way to External is a predefined `Allow All
    Traffic` (read off the controller on 2026-11-05,
    Aetf/kluster-ops#709). So this policy opens nothing the default
    has not: it declares the egress the design relies on — a node
    whose control plane is in a cloud region has to be able to leave
    the site — rather than leaving it to a default the program does
    not own.
3.  **cluster zone → Internal: allow**, both families, every
    protocol, return traffic admitted. This is the direction the
    recorded cross-VLAN dependencies run in — the home-automation API
    on the IoT VLAN and everything else a workload initiates toward
    the home. What a workload may call is decided where the workload
    is declared: the application base denies every application pod
    the home's networks, the cluster VLAN's other residents and the
    overlay, and a component opens an address and a port there by
    declaring it as its namespace's reach
    (declarative/workloads.md §1, cluster-infra.md §2). Narrowing it
    here would move that decision behind a gateway credential. This allow
    admits a home machine's global IPv6 address as it admits its private
    ones. What holds every pod from that address is the cluster's
    `deny-home-delegated-prefix` policy, referencing
    `CiliumCIDRGroup/home-delegated-prefix`, which `worker-gua-sync`
    keeps aligned with the worker's live delegated IPv6 prefixes
    (cluster-infra.md §2). A node, and a pod on the host network, reach
    it over this allow, as they reach the home's private addresses.
4.  **Internal → cluster zone: return traffic, then the IoT VLAN
    dropped, then allow.** The allow gives the trusted VLANs the reach
    they have to every host of the Internal zone — debugging straight
    at a node, a ping, a host path that hairpins. The drop is an IPv4
    and an IPv6 policy sourced from the IoT VLAN's network object, and
    an IPv6 one from what the gateway routes onto the VLAN, all ordered
    **before** the allow because here the allow is the broad rule:
    declared after it, a drop would match nothing while reading as if it
    were in force.
    Talos apid, the kubelet and BGP are off the table for the LAN's
    least-trusted population, and nothing recorded is severed — every
    recorded IoT-originated dependency targets the pool, not the node
    subnet. Structurally it is rule 1 one zone over: the
    zone stays open, the untrusted subpopulation is carved out.

    **The first row is a return-only allow**, both families, the whole
    Internal zone. The drop is stateless, and it ranks ahead of
    `cluster-internal (Return)`, which sits where the pair's predefined
    policies start, so with nothing before it the drop takes the reply
    to every connection a node opens toward the IoT VLAN, the direction
    rule 3's dependencies run in. The row matches related and
    established traffic alone: the IoT VLAN still opens nothing, and
    what is neither, an invalid packet included, meets the drop. The
    drop cannot carry the state itself, because at the pinned provider a
    `CUSTOM` state list reads back null and `physical` plans an update
    on every run (filipowm/terraform-provider-unifi#205).

    Rule 1's drop needs no such row. It matches traffic to the pool, and
    a pool address opens no connection toward the IoT VLAN: a workload's
    connection leaves masqueraded to its node's address, so the reply
    enters on this pair, and the flows the census admits into the pool
    are opened by the IoT side and rank ahead of that drop.
5.  **qbittorrent inbound-v6 allow**: on `External → cluster` targeting the
    cluster zone whole (no destination IP list), on the port and transports
    of its row in the exposure census (`qbittorrent-peer`,
    `conventions.routes.SiteForward`). Because the cluster VLAN is the
    zone's sole network, the controller compiles the allow onto
    `UBIOS_ALL_NETv6_br7`, the bridge's live address set, so ISP delegated
    prefix rotations leave inbound IPv6 in force with no apply — the same
    network-scoped pattern rule 10 uses on the server LAN. In the cluster,
    `worker-gua-sync` follows the worker's live global address over
    `AF_NETLINK` (declarative/cluster-infra.md §2).
6.  **qbittorrent v4 peer-port forward** — target the worker at
    `192.168.70.10`, on the same row's port and transports as the
    pinhole. The census's other forwards are those of
    rules 9 and 10. The cluster's management needs none: it rides
    the NLB, and the runs reach the home over the overlay. The target is the
    worker's node address because that is the address the application's
    outbound peer traffic wears, masqueraded to its node
    (cluster-infra.md §2), so a peer sees one endpoint rather than two;
    the address plan states it, so the forward never waits on the worker
    booting.

    **It is declared because qbittorrent runs on the worker**, which
    the optional `qbittorrentOnWorker` key says, set in
    `Pulumi.physical.yaml`. With the key unset, no forward is declared.
    A mapping a server-LAN device asks for on the port stands beside
    the forward, since the gateway's port-mapping daemon does not
    refuse a mapping on a forward's port (rule 7), so which of the two
    answers the port is the order of their chains, and nothing reports
    it. The legacy qbittorrent asks for one from the homelab host while
    it runs, so what holds the port is read, and cleared, before the
    key is set (cluster/migration.md §2, Wave D).
7.  **External → Gateway: ZeroTier's UDP to the gateway's overlay
    member**, both families, on `conventions.overlay.UDM_PORT` alone,
    the one port its daemon binds (§1), with no address on
    either side, since the zone is the device's own addresses and a
    peer may be anywhere. **UDP only**: TCP on the same number is the
    daemon's control API, which stays behind the WAN-local chain's
    `NEW` drop (§4.1). A peer's first packet therefore reaches the
    member, and the direct path needs no hole punching (§2.6). The pair
    held no custom policy when read (§4.1), so the census owns it whole
    from its first apply: a WAN-local rule made by hand, a VPN port
    say, is drift there as anywhere and becomes a row. What it exposes
    and why that passes is threat-model.md §2.8.

    **No two rows open the same port and transport at the WAN
    address**, the forwards, the allows to Gateway and the mapping rule
    8 asks for being the rows that do. A forward on this port would
    rewrite the packets meant for the gateway's own daemon toward
    another host, the allow reading as in force while the member is
    relayed, and `tests/test_unifi.py` holds the relation over the
    census. The mapping is held to it because the gateway's
    port-mapping daemon does not catch the collision: its in-use check
    reads the device's own sockets and the rules at the top of
    `PREROUTING`, and the controller's forwards sit in chains of their
    own. So a mapping on a forward's port would stand beside the forward
    with nothing refusing it, and one on this port would be refused, the
    host's daemon taking the next port up, a working mapping on a port
    no reader names.
8.  **UPnP and NAT-PMP for the server LAN alone, and the reservations
    that hold the homelab host's address, the UPS card's, the XPS
    workstation's and the PS4's.** The service is on when the
    site's switch is on and answers each network whose own opt-in is on:

    -   the site's gateway settings, `unifi.SettingUsg`, adopted by
        `conventions.gateway.UNIFI_SETTING_USG_ID`, of which the census
        owns the UPnP block: on, in secure mode, NAT-PMP beside UPnP,
        toward the primary WAN, `WAN`; and the timeouts of rule 13.
        Every other input is ignored but
        the one the provider refuses on this controller, and an update is
        applied with the reading and the diff above;
    -   the cluster network's opt-in, declared off on the network the
        census declares;
    -   the server LAN's opt-in, on, **held in the console**.

    **The server LAN's opt-in is the console's, and `gateway-health`
    holds it.** Its network object, the controller's `Default`, is not
    the census's: the pinned provider's update of a network is a PUT of
    the whole object built from its schema, which reads nothing first,
    so a field its client library marshals without `omitempty` and no
    input sets goes at its zero value whatever the document holds. On
    the server LAN that is `is_nat`, `dhcpdv6_allow_slaac`,
    `ipv6_pd_auto_prefixid_enabled`, `dhcpd_conflict_checking` and
    `lte_lan_enabled`, all on today. Upstream's own record of it is
    [filipowm/terraform-provider-unifi#201](https://github.com/filipowm/terraform-provider-unifi/issues/201).
    So the opt-in is set by hand in the console, once, on the WAN's
    panel: Settings → Internet → Internet 1 → Advanced (Manual) → UPnP,
    which takes the LAN networks it answers, with NAT Port Mapping
    Protocol and Secure Mode beneath it. Its save writes
    `upnp_lan_enabled` on each network chosen and the site's UPnP
    settings, the block the census owns, so the panel is saved at the
    census's values. `gateway-health` reads that the networks the service answers are
    the ones this rule names, the server LAN and no other (§1.6). A
    mismatch is a finding the daily check mails, naming §3's "UPnP
    answers other networks than rule 8 names".

    **The console-held setting and its reading are one layer**, made of:

    -   this paragraph and the one above it;
    -   `CONSOLE_HELD` in `components/gateway/unifi.py`, the networks
        whose opt-in is held in the console, which `PortMapping`
        accepts in its networks beside the cluster VLAN;
    -   `gateway-health`'s reading: `PSQL`, `CONTROLLER_DB_USER`,
        `CONTROLLER_DB`, `UPNP_QUERY`, the `upnp_*` keywords
        `health_program` renders its template with and `Playbooks.upnp` in
        `components/gateway/__init__.py`, the template's block that reads
        the opted-in networks, and §1.6's reading 10;
    -   §3's "UPnP answers other networks than rule 8 names";
    -   the reading's cases and their `runuser` stand-in in
        `tests/test_gateway_health.py`;
    -   the tripwire, `test_the_console_held_opt_in_stands_on_the_provider_release_it_was_read_at`
        in `tests/test_unifi.py`, red once the `filipowm/unifi` pin in
        `Pulumi.yaml` moves off 1.1.0, the release the zeroing was read
        at;
    -   the sentence on it in operations.md's provider row.

    **It comes out** once the pin reaches a provider release whose
    network update keeps the fields it does not model. The tripwire's
    first step is to read again the body an update of `Default` sends
    at the new pin, with a run of the pinned engine and provider against
    a stand-in controller serving the recorded document. Where the
    zeroing is gone, the census adopts the server LAN's network object,
    declaring its opt-in with this rule's other owned fields, the
    adopted networks take `CONSOLE_HELD`'s place in `PortMapping`, and
    the rest of the list is deleted.

    The IoT and container VLANs' network objects are the console's,
    opted in nowhere, and the same reading answers for them. On the
    device an opt-in is a bridge the port-mapping daemon listens on:
    its configuration names each opted-in network as a `listening_ip`,
    `br0` for the server LAN, and its access list denies port 0 and
    no other (§4.1). What holds a request to its requester is the
    protocol and the mode, not the list. **Secure mode** holds every
    UPnP request
    to the requester's own address, and NAT-PMP maps only to its sender
    in any mode. **NAT-PMP is on because its mappings lapse**: ZeroTier
    asks NAT-PMP first, for a 600 s lifetime renewed every 300 s, so a
    mapping nothing holds is gone within ten minutes, while a UPnP
    request with lease 0 gets the daemon's clamp of seven days. The
    controller sets no limit on how many mappings there are or how long
    they last.

    **The one mapping this repository asks for** is the homelab
    member's: UDP `conventions.overlay.HOMELAB_PORT` at the WAN address
    to the same port on `conventions.homelab.HOMELAB_HOST`. The host's
    daemon binds that port as its third and asks for the same number
    outside (homelab-host.md §4). On a refusal it walks up from it, and
    it takes whatever external port a NAT-PMP answer names, so the
    mapped port is `HOMELAB_PORT` unless another device on the server
    LAN already holds that port at the WAN address. It pushes the mapped
    address to its peers on each bind refresh, every 30 s, so a
    runner's packet to it reaches the member (§2.6). The DNAT, its
    filter admission and the masquerade that keeps the host's
    third-port flows on that port are what the gateway's daemon renders
    for the mapping. The mapping is no controller object, and the row
    names it (`PortMapping` in `components/gateway/unifi.py`) because
    it holds a port at the WAN address, which rule 7's relation reads.
    Every other device on the server LAN may map ports for itself as
    well, and over IPv6 ask for a pinhole, which the daemon's IPv6
    chain holds (§4.1). What it opens is its own, and why that exposure
    is accepted is threat-model.md §2.8–§2.9.

    **A lapsed mapping** goes unreported by the host: its daemon keeps
    pushing the last mapped address after the gateway stops holding it,
    and a runner's packet to that address meets the WAN drop. A lapse
    inside one renewal period heals at the next. One that outlasts it
    means the gateway refuses the renewal, or no longer serves port
    mapping on the server LAN: a console change to the site's UPnP
    block, which the drift run's preview shows since it is owned, or to
    the server LAN's opt-in, which `gateway-health` reports; a
    provisioning that did not start the daemon; or a firmware upgrade
    that changed how the service is rendered. §3's "The homelab member
    reads `RELAY`" is the reading.

    **Removal** is the block declared absent, the row's `networks`
    emptied, and applied, never the row dropped: the settings resource
    has no delete, so a dropped row writes nothing and leaves the
    service on. The server LAN's opt-in is turned off in the console with
    it, which `gateway-health` then reports until the row's `networks`
    no longer names the server LAN.

    **The reservation** keys the host's MAC, on the server LAN's network
    object, to `HOMELAB_HOST`'s address, so the DHCP server hands the host that
    address and no other: a `unifi.User` with a fixed IP. A secure-mode
    mapping goes to whatever address the host holds. Were a lease to
    move it, the old mapping would hold the port until it lapsed and the
    host's daemon would take the next port up, an endpoint no reader
    names. The address is the
    one the host's lease holds, so the reservation moves nothing. It takes over the client the controller
    already knows by the MAC. A destroy calls nothing on the controller
    (`skip_forget_on_destroy`): the client keeps its name, note and
    fixed IP. So removing the row, or a MAC change that replaces it,
    leaves the reservation in force until it is cleared in the console,
    which is the step that goes with the row's removal. The console
    shows the client by the first label of
    `conventions.homelab.HOMELAB_HOST_NAME`, the host's DHCP hostname
    (whose retiring `home.arpa` spelling stays as a transitional rewrite
    until clients move to `homelab.h.ucw.phd`, declarative/dns.md §4). A reservation is keyed on the network object
    whose id the census records (`CONTROLLER_NETWORKS` in
    `components/gateway/unifi.py`, from
    `conventions.gateway.UNIFI_NETWORK_SERVER_LAN_ID`), looked up by that
    id, so a site that holds no such object fails the preview by name,
    and a reservation on another site network is refused when the row is
    built.

    **The UPS card's reservation** keys the card's MAC to
    `conventions.UPS_CARD`'s address on the server LAN, where the card
    takes its address by DHCP. The relay of its row of the exposure
    census dials that address (`conventions.routes.EXPOSURES`, `ups`),
    so a lease that moved it would leave the card's name answering with
    whatever then holds the address. It is a `unifi.User` like the
    host's, with the same takeover of the known client and the same
    destroy that leaves it in force, and the console shows it as `ups`.

    **The XPS workstation's reservations** key both of its server-LAN
    interfaces — `xps-wired` for `conventions.XPS_WIRED` (the USB-C
    dock Ethernet MAC) and `xps-wifi` for `conventions.XPS_WIFI` (the
    built-in Wi-Fi permanent MAC) — so `xps.h.ucw.phd` answers LAN
    clients with stable addresses whether the laptop is docked or on
    Wi-Fi (declarative/dns.md §3). Both interfaces run `stable-privacy`
    IPv6 rather than modified EUI-64, so both are
    `conventions.SiteDevice` entries with no derived ULA. Each is a
    `unifi.User` like the others, with the same takeover of the known
    client and the same destroy that leaves it in force, shown in the
    console as `xps-wired` and `xps-wifi`.

    **The PS4's reservations** key both of its interfaces, `ps4-1` and
    `ps4-2` for the two of `conventions.PS4` in their order, to addresses
    on the server LAN, since the list of Sony's names blocked for it names
    it by these (§1.7). Which of the two is the wired one is not known,
    and nothing depends on it. Neither MAC address has been seen on the
    network (read 2026-12-30), so the controller holds each client by its
    reservation alone, which made it rather than took it over. Whether the
    two are right shows when the PS4 is next on: the console then lists it
    at one of these addresses. Each is a `unifi.User` like the others
    otherwise, with the same destroy that leaves it in force.

    Home Assistant's reservation is the console's and no row (rule 1).
9.  **The home site's front: TCP 443 from the internet to the worker, in
    both families, and `kluster-ddns` keeping public `A` and `AAAA`
    records.**
    `wan-gw` answers there (cluster/architecture.md §3.3), and which names
    it answers is each row's to say, so no application is named here and
    the rule waits for none. The two families are one front:

    -   **IPv4** is a forward of the WAN's 443 to the worker's
        `192.168.70.10`. The controller adds an allow of its own on
        External → cluster for each forward, so no policy is declared
        beside it. The worker sees the client's own address. The gateway's
        rewrite names no interface of entry, so it takes what a home
        client sends to the home's own address too. That is how such a
        client reaches a row with no home side over IPv4, the resolvers
        answering its name with the public records (declarative/dns.md
        §5). All of this was read on 2026-12-26.
    -   **IPv6** is an allow on `External → cluster` targeting the cluster
        zone whole (no destination IP list, compiled onto
        `UBIOS_ALL_NETv6_br7`, beside rule 5), so ISP delegated prefix
        rotations leave TCP 443 in force without an apply.

    443 alone is opened, over TCP. Port 80, where `wan-gw` answers with a
    redirect, is not: a client that is given `https` never asks there.

    **`kluster-ddns` keeps both `A` and `AAAA`** for every host in
    `conventions.hosts.ddns_entries()` (`uplink_targets()`, today
    `homelab.h.ucw.phd` and `worker.wan.ucw.phd`;
    `home.front.unlimited-code.works` aliases `worker.wan.ucw.phd` in
    `dns`, declarative/dns.md §2), delivered onto the
    device through `DevicePersistence` (`components/gateway/ddns.py`)
    rather than the network controller: `/data/custom/bin/kluster-ddns`
    (standalone Python 3 standard-library executable),
    `/data/custom/units/kluster-ddns.service`,
    `/data/custom/ddns/config.json`, and the root-`0600` Cloudflare API
    token file `/data/custom/ddns/cloudflare.token` (from
    `gatewayDyndnsToken`, credentials.md §3, outside the controller's
    database and autobackups). The daemon binds a read-only `AF_NETLINK`
    (`NETLINK_ROUTE`, `RTMGRP_IPV4_IFADDR | RTMGRP_IPV6_IFADDR`) socket,
    performs an initial `RTM_GETADDR` dump, and reconciles against
    Cloudflare API v4:

    -   `A` follows the global IPv4 address on `eth8`, leaving existing `A`
        records untouched across transient WAN flaps;
    -   `AAAA` combines each target bridge's non-deprecated, non-tentative,
        non-`dadfailed` global `/64` (outside `fc00::/7` and `fe80::/10`,
        highest `preferred_lft`) with the modified EUI-64 interface
        identifier of the target's MAC, debouncing bridge IPv6 changes by
        10 seconds and deleting `AAAA` only after 60 seconds of continuous
        absence of any global `/64`;
    -   every record is kept direct (`proxied: false`) at
        `conventions.ANCHOR_TTL` (300 s), updated in place with `PUT`
        (preserving Cloudflare's record ID), created with `POST` when
        absent, and deduplicated with `DELETE`;
    -   steady state makes zero Cloudflare API calls; failures retry with
        capped exponential delays (`30 -> 60 -> 120 -> 300 s`) and re-list
        Cloudflare before retrying;
    -   `gateway-health` (§1.6 reading 14) verifies both `A` and `AAAA`
        daily against live kernel state.
10. **The ssh of each host the internet reaches by it**, one whose row
    sets `internet_ssh` (`conventions.hosts`; homelab-host.md §8), today
    TCP 59902 to the homelab host. The port is the same number at the
    home's addresses and on the host. IPv4 gives the whole home one
    address, where the port tells the hosts apart, so no two share one.

    -   **IPv4** is a forward to the host's address, and the host sees the
        client's own.
    -   **IPv6** is an allow on External → Internal that names the host's
        network and the port, and no address. The controller keeps each
        network's /64 of the prefix in a set of its own (§4.1), so the
        allow is right after a change of prefix with nothing applied. It
        opens the port toward every device of that network. That gives a
        stranger nothing to reach unless such a device listens there, and
        each of them can open a port of its own through rule 8.

    **The name** is the host's own, `homelab.h.ucw.phd`: `kluster-ddns`
    keeps both its `A` and its `AAAA` from `eth8` and `br0` (rule 9),
    while `dns` declares only its `CAA` (`issue ";"`) record
    (declarative/dns.md §1.1, §2).
11. **Home → an overlay address: return traffic, then a refusal**, IPv4
    alone, on rule 1's pair and behind its rows. A home device that is
    not on the overlay is refused at once, so a client that holds a
    second address for the machine goes on to it. Were the connection
    forwarded, it would complete its handshake and stall wherever the
    member has a leg on the client's own network (§2.2), and the client
    would have nothing to act on.

    **What it closes** is the way through the gateway from every network
    of the Internal zone to another machine's overlay address. Two of
    those paths would work without the rule, since the replies come back
    through the gateway: to a member at home from a network it has no leg
    on, and to a member away that holds the tunnel. No path of the design
    runs either way. A member reaches another over its own overlay
    interface, and the gateway forwards nothing of it. The gateway's own
    overlay address is on the pair toward Gateway (§4.1), and answers
    from home. The cluster zone's pair is rule 2's, which this leaves as
    it is.

    **The first row is a return-only allow**, for rule 4's reason: a
    refusal of new connections alone would be planned again on every run
    at the pinned provider, so the refusal matches every state and the
    replies pass ahead of it. They are what the home answers to a device
    on the tunnel, and what the resolvers answer to a run of `dns`
    (§2.2).

    **A packet that connection tracking holds invalid is refused too**,
    where the pair's predefined policy drops it. The manual of
    `iptables` advises the drop, since the answer to a late duplicate
    can end the connection it belongs to. Here that is a connection
    through the tunnel, which is sized for one person's temporary use
    (§2.2). Once the provider reads a state list back, the refusal
    states new connections alone, and the first row goes.

    **Were the refusal in force without the allow ahead of it**, a device
    on the tunnel would lose the home networks and the resolvers, and a
    run of `dns` its replies. The gateway's own overlay address, and what
    goes from member to member, do not pass this pair. So `physical` is
    run again, which dials only those and writes the order. A person away
    closes the tunnel, whose resolver is dark with the rest, and pauses
    the refusal in the console at `https://10.144.1.1`.
12. **The PS4's DNS: refused, but over IPv4 to the home's networks.** The
    home's two resolvers block Sony's names for the PS4 by its IPv4
    addresses (§1.7), so the block holds only for what it asks them, from
    those. Port 53 is refused over UDP and TCP, from either of its
    interfaces, by three policies:

    -   **Internal → Internal, IPv6.** The home's networks hand out the
        resolvers' IPv6 addresses beside the others, and over IPv6 a
        resolver cannot tell the PS4 from another client.
    -   **Internal → External, both families**, behind the rows of rules 1
        and 11: a resolver outside, typed into the PS4.
    -   **Internal → Gateway, both families**: the gateway's own resolver,
        which blocks nothing, typed in as the router's address.

    The source is the MAC address of each of its interfaces,
    `conventions.PS4`, since it draws a new IPv6 address at every
    reconnect ([observed on its release
    3.50](https://toreanderson.github.io/2016/06/15/ipv6-support-in-the-playstation-4.html)).
    Every other device's DNS passes, and so does all else that the PS4
    sends. The rows name no resolver, so one that somebody ran on another
    of the home's networks would answer the PS4 over IPv4. One on a
    cluster node, or on the PS4's own network, would answer it in either
    family: none of the three is on the pair toward the cluster, and what
    stays on one network never passes the gateway. The design runs none there.

    **It is a refusal and not a drop**, so that the PS4 goes on to its
    next resolver at once.

    **The way back is a pause in the console, and then a revert.** The
    pause comes first, since a revert has to be merged, by somebody who
    needs names for it. The console is opened at `https://192.168.80.1`,
    by its address, since names may not resolve. A pause outlasts a merge,
    whose run does not refresh, and a refreshed run ends it.

    -   **Somebody else is refused too**: all three policies, `kluster PS4
        DNS …`, are paused. The resolvers themselves send DNS on two of
        these pairs, to the internet for the names of their upstreams and
        to the gateway for the hosts' zone (`BOOTSTRAP` and
        `FORWARDED_ZONES` in `components/dns/resolver_settings.py`). So a
        row that matched more than the PS4 would in time leave the home
        with no DNS.
    -   **The PS4 resolves no name at all**: "kluster PS4 DNS to home
        addresses (v6)" is paused. Whether the PS4 goes on from IPv6 to
        IPv4 is not known, and this is what it looks like where it does
        not. What would close the way over IPv6 in place of that row is
        that the server LAN hands out no IPv6 resolver, to any device of
        it: a setting of the network object, which is the console's
        (rule 8).

    **Internal → Internal is shared with the operator**, whose two
    policies for Matter stand there ahead of the refusal. The operator has
    said that they stay in the console. As read on 2026-12-30:

    -   "Allow IPv6 UDP mDNS and Matter", ICMPv6 from anywhere to
        anywhere.
    -   "Allow IPv6 mDNS & Matter", UDP over IPv6 to anywhere, from an
        address of `fe80::/10` or `fd00::/8` and from source port 5353 or
        5540.

    **Neither lets a query of the PS4's past the refusal.** The first
    holds no DNS. The second names the port that a packet is sent from,
    and a query is sent from a port that the system draws, from a range
    that begins far above both: 10000 at the lowest in FreeBSD, which the
    PS4's system is built on. A query over TCP matches neither. So the
    pair has no order, and the refusal stands behind the two, ahead of the
    predefined accept.

    **Internal → Gateway carries no other row**, and is the census's whole
    all the same. So a rule by hand from the home's networks toward the
    gateway is drift, and becomes a row.

    **The rows as the device holds them:**

    ```sh
    ssh gw 'rows=$(for t in iptables ip6tables; do for c in LAN_LAN LAN_WAN LAN_LOCAL; do $t -S UBIOS_${c}_USER | grep policy_src_clients_ | sed "s/^/$t /"; done; done); echo "$rows"; echo "$rows" | grep -oE "[A-Za-z0-9_]*policy_[a-z_]+_[0-9]+" | sort -u | while read -r set; do ipset save "$set"; done'
    ```

    `iptables` has a `REJECT` in `LAN_WAN` and in `LAN_LOCAL`, and
    `ip6tables` in all three, each for UDP and for TCP, in one line or
    two. One that is missing, for either transport, is a way that is open.
    Each line names a set of clients, which holds both of the PS4's MAC
    addresses, in capitals, and a set of ports, which holds 53.

    **What stands ahead of the refusal between the home's networks**,
    where no order would report it:

    ```sh
    ssh gw 'ip6tables -S UBIOS_LAN_LAN_USER | sed "/policy_src_clients_/q"'
    ```

    It ends on the refusal. Each `ACCEPT` ahead of it is one of the
    operator's two: of ICMPv6, or of UDP from a set of source ports, with
    no `!` ahead of the protocol or of the set. Any other that takes in
    port 53 is a way that is open, and so is a chain that ends on anything
    but the refusal.

    **That nobody else is refused**, asked from the root of a checkout on
    the homelab host, over each of the three pairs, before the rows are
    made and after:

    ```sh
    for resolver in fd1a:665f:8bcb:5::a00:503 1.1.1.1 192.168.80.1; do echo "$resolver: $(mise x -- doggo --short cloudflare.com A @$resolver | tr '\n' ' ')"; done
    ```

    Each line has an address behind the resolver's. Where all have none
    before the rows are made, it is the command that fails, and nothing is
    applied until it is mended. Where one has none that had one before,
    the way back is taken, for all three.

13. **A UDP flow is kept for 300 s**, in both families and for every
    device of the home, on the site's gateway settings that rule 8
    adopts: `udp_other_timeout`, for a flow with one exchange or no
    answer, and `udp_stream_timeout`, for a stream, both
    `UDP_FLOW_SECONDS` in `components/gateway/unifi.py`, with
    `timeout_setting_preference` at `manual`, without which the
    controller keeps numbers of its own, 30 and 180. What the number has
    to outlive is §2.6's last item, and
    [RFC 4787](https://www.rfc-editor.org/rfc/rfc4787#section-4.3)
    recommends no less to any NAT.

    **The other timeouts stay the console's**, TCP's, ICMP's and the
    generic one: the write sends each back as the stack last read it. They
    are what the device's kernel holds under `auto`. Under `manual` a default that a release
    of the controller changes no longer reaches them.

    **What it opens**: no port. An address outside that a device at home
    has sent to can answer that device for five minutes, where it could
    for half a minute or three (threat-model.md §2.8).

    **That the kernel holds the number is read on the device**, since the
    controller's document can say 300 while a release no longer puts it
    into the kernel, and no preview shows that. It is read after an
    apply that changes it, and on every run that moves UniFi OS or the
    Network application, before and after (operations.md §2.10 step 10,
    `udp`). A run that moves UniFi OS restarts the device, so that is
    read with it.

    **What it costs is room in the kernel's table of flows**,
    `nf_conntrack_max`, 65,536 for the whole home. Under 30 and 180 s, a
    table of `total` flows, `short` of them UDP with no stream and
    `stream` of them UDP streams, comes under 300 s to at most

        total + 9 × short + 2/3 × stream

    since a short flow stays ten times as long and a stream five thirds
    as long. It is less where a flow is used again within that time. Read
    every five minutes on 2026-12-31 from 04:09 to 11:39, the table held
    at most 3,045 flows, and the bound came to at most 8,969.

    **The number does not stand where the bound passes half the table**,
    32,768, which about 3,000 short flows at one time bring it to. It is then
    not applied: ZeroTier's contact leaves nothing to lower, since its
    low-bandwidth mode takes up to 249 s. Where it is applied, the
    table itself is what counts, and past half of it the way back is
    taken. A full table refuses new connections,
    and §3's "The gateway's table of flows fills" is what to do then.

    **The way back is an apply of 30, 180 and `auto`, declared on the
    same three inputs.** Taking the inputs out does nothing: an input
    the census stops naming is ignored, and the controller keeps what it
    was last sent. The keys that the provider's first write adds to the
    document at zero stay in it either way.

Nothing else is declared. The WAN address also answers on whatever a
device on the server LAN maps for itself through rule 8, and such a
device's IPv6 address on whatever pinhole it asks for, for as long as
the device renews the mapping. Those mappings are run-time state of the
device's port-mapping daemon, not controller objects: no preview shows
them, and the census does not list them. A custom policy on a pair this
census orders that is not a row of it is drift.

### 4.3 Zone-matrix target state — two phases

**Phase 1 (ships with the cluster rollout)**: exactly the census
above. The cluster zone is **open to Internal and External, and open
from Internal with the IoT source carved out**; of those, a new zone's
defaults open only the way to External, which the census declares all
the same (§4.2 rule 2). LAN→LAN stays open, but for one device's DNS
over IPv6 (§4.2 rule 12); the zero-isolation fact remains a
dependency-in-force, now with the cluster VLAN sitting outside it as a
zone whose policy can be tightened on its own schedule.

The carve-out is the only reachability the cutover removes, and it
has **zero known dependents**: every recorded IoT-originated flow — a
television reaching jellyfin and a device reaching `haos` at the media
VIP, Home Assistant reaching the pool — goes to a pool address and not
a node-subnet one. Anything discovered afterward is an enumerated-allow
diff on the pair, not a rollback.

**Phase 2 (deferred, adoption-triggered — the Longhorn treatment)**:
**IoT → {Internal, cluster zone, `lan` pool} as one default-drop with
enumerated allows.** Two of the three legs already exist — the
cluster-zone leg is census rule 4's drop, the pool leg is census rule
1 — so what adoption actually flips is **IoT→Internal**.

-   **Trigger**: migration complete and stable (Wave F done, legacy
    retired) *and* the IoT dependency census verified over an
    observation window — both, not either.
-   **Adoption-day facts to gather**: enumerate IoT-VLAN-originated
    flows into br0/br5 from a UDM traffic-flow observation window
    plus the recorded dependency list (media-consumption flows are
    already carved out structurally via `media-gw` — §4.2 — and
    carry over unchanged). Two dependents are known in advance and
    are what make this leg the hard one: **mDNS discovery from the
    televisions and media devices**, and **Internal personal devices
    → AirPlay-class sessions on those televisions** — a bidirectional
    pattern where discovery crosses the VLAN boundary both ways
    before the session runs Internal→IoT. Making that path reliable
    and then enumerating it is its own post-bring-up project,
    `kluster-ops#85`, deliberately not bring-up work; phase 2 cannot
    flip ahead of it without bricking casting. Special attention also
    to **HAOS — the IoT VLAN's most capable resident**: every
    integration's outbound target (LAN services, UDM APIs) becomes an
    allow-list candidate the moment the default flips; the cluster's
    VIPs are allowed to it already (§4.2 rule 1).
-   **Shape when adopted**: an IoT→Internal default-drop zone policy
    plus enumerated address-group/port allows, joining the two legs
    already declared — previewed Pulumi changes over the
    already-existing declaration channel; adoption is a diff, not a
    project.
-   **Why deferred**: the dependency census is unverified, and a
    wrong drop bricks home automation mid-migration; nothing in the
    rollout depends on it — phase 1 already covers M2's actual
    exposure (IoT reaching the cluster's admin UIs and now its node
    ports too).
-   **Untouched by design**: the LAN→IoT direction stays open (home
    automation reaches its devices, and so do the AirPlay sessions);
    phase 2 constrains only what IoT may initiate.

### 4.4 What intrusion prevention inspects, and what it leaves out

The controller's intrusion prevention inspects two networks: the server
LAN, which the controller names `Default`, and the IoT VLAN. Traffic
that matches one of its signatures has the gateway drop the pair of
addresses, on the port it matched on, for 300 s. Some signatures read
the answers of plain HTTP, and an ordinary one can match: Home
Assistant's `403` to a request for a camera's stream with an expired
token, which its app sends when it comes back to the front, is signature
2101201, `GPL WEB_SERVER 403 Forbidden`.

The console's Detection Exclusions leave out what is ordinary here:

| Left out | Direction | What it is for |
| --- | --- | --- |
| The server LAN, `Default` | towards it | Traffic to a device of this network raises no block, whichever network it comes from |
| The IoT VLAN | towards it | The same, for this network |
| The container VLAN, `Container` | both | The home resolvers are on it, and every device at home asks them in the clear. The query comes from an inspected network |
| The worker, `192.168.70.10` | both | The cluster's connections to devices at home leave masqueraded to this address ([declarative/workloads.md](../declarative/workloads.md) §4), so one block of it cuts a device's name off for everyone |

The rows hold for IPv4. The detector suppresses no IPv6 address, so IPv6
to and from the two networks is inspected in both directions.

**What that leaves inspected** over IPv4 is what a device of the two
networks sends to an address the table does not hold: the internet, the
`lan` pool, the overlay. What is sent to such a device, from the
internet included, raises nothing.

**A path between a device at home and the cluster, or a device on the
tunnel (§2.2), needs an exclusion when it meets every one of these
conditions:**

-   the device is on one of the two inspected networks;
-   the path crosses the gateway;
-   what the device sends on it, its request or its answer, is in the
    clear, so that a signature can read it. Plain HTTP is today's case.

The worker's row covers every such path whose other end is the worker's
IPv4 address. One whose other end is another address, a second node's or
a `lan` pool address the device opens a connection to, needs a row of
its own before it opens. Over IPv6 a path needs one whatever its other
end, in both directions.

Today's paths, by that condition:

-   **Home Assistant** meets it: the IoT VLAN, plain HTTP, reached by
    its relay and by alertmanager's posts to its webhook.
-   **The UPS card** does not: it is on the server LAN, and its relay
    dials it over TLS.
-   **thread-dashboard** does not: its relay dials the homelab host's
    leg on the cluster VLAN, which it reaches over `kvmbr1` without
    crossing the gateway ([homelab-host.md](homelab-host.md) §2).
-   **The Gateways' plain-HTTP listener** meets it, since a browser at
    home that asks a VIP over `http://` sends its request in the clear,
    and is left inspected because a match costs little: it keeps that
    one client from port 80 of that VIP, which answers it only
    redirects, and leaves port 443 alone.
-   **Home Assistant from the tunnel** meets it, since its answers leave
    the IoT VLAN in plain HTTP for an address of the overlay, and is
    left inspected because a match costs little there too: it keeps that
    one device from Home Assistant's port for the 300 s. The path is for
    a person away while the cluster is down (§2.2), and the public name
    serves everybody else.

**The exclusions are held in the console**, under
`CyberSecure → Threat Management → Detection Exclusions`, and the table
above is their record. The pinned provider, `filipowm/unifi` 1.1.0,
cannot declare them. Its `unifi.SettingIps` writes exclusions as the
`suppression` field of the controller's `ips` setting, and Network 11.1
keeps them in a setting of its own, `ips_suppression`, which the
provider neither reads nor writes. Each write also carries the rest of
`ips`, and sends ad blocking, DNS filtering and the honeypot switched
off unless the declaration or its state lists them.

No preview and no reading of `gateway-health` compares the console with
this section. So a change to an exclusion is made in the console and in
the table in one sitting, and a gateway that was reset, replaced or
restored from an autobackup has the inspected networks and each row read
against this section, and what is missing entered again.

What a block looks like from the cluster's side, and how it is read and
cleared, is [operations.md](../operations.md) §13.8.
