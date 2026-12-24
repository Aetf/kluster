# Gateway Cutover

**Where it stands.** The window ran on 2026-11-05, and every step of
§8 had run by 2026-11-15 (`kluster-ops#75`). Of §7, the routing
retirement's targeted apply ran on 2026-11-14 (`kluster-ops#736`), and
the device deletions on 2026-11-22 (`kluster-ops#935`), so §6's
rollback of the whole gateway no longer exists (§7). What is left of
§7 is each absorbed tracker's removal commit, which `kluster-ops#79`
holds.

So what follows is the procedure as the window and §8 ran it, with
§7's progress recorded in place, and with each run of `pulumi` against
`physical` or `dns` written through `ci-stack`, as one is typed today.
Where it says *yet*, *will* or *before the window*, it describes the
device at that point of the procedure, not the device today, which
gateway.md §1 describes.

The one maintenance window that hands the device over: it stops being
converged by the retiring gw-config repository and starts being converged
by this program. It is the opening of the bring-up ceremony
([gateway.md](gateway.md) §2.5) — the first push from this program is
the push this window prepares for, and what has to happen before it is
moving the live container state to where the declaration expects it.
§8 carries the steps of the first milestone's bring-up that follow
the ceremony and are not the gateway's: the bring-up verifications
that need no network plugin, the `dns` stack's first `up`, CI's overlay
identities and the zones' DS records.

Everything below runs as `root` in a LAN session on the device, except
where a step says otherwise. That is not a preference: there is no
overlay member yet — the member is one of the things this push delivers —
which is why the ceremony's first three steps dial the LAN.

The steps that run `pulumi` against `physical` or `dns` run on the
operator's workstation instead, from the root of the checkout that holds
`.credentials/`, through `ci-stack` (framework/pulumi.md §3.4). It gives
each run the passphrase of the stack it names, and `physical` is under
one of its own before this window opens (§3).

## 1. Why there is a window

The window ran on 2026-11-05 (`kluster-ops#75`). It opened on a device
that held nothing this program declares: the `physical` stack had no
state, so every name it declares was free, and each root filesystem was
pulled fresh by pin rather than adopted from what was there. The device
was not free. It ran three machines under the layout gw-config built,
and two kinds of state under that layout could not be derived again at
the window:

-   **Each resolver's live configuration** — `AdGuardHome.yaml` and the
    data beside it. At the window this program declared for a resolver
    an *initial* state, installed only into a state directory that had
    never held one, so a resolver whose state was not in place before
    the push would have come up on it, with the LAN's filters, clients
    and rewrites gone. Since Aetf/kluster#935 a resolver machine is given
    no configuration at all: an instance whose state directory holds no
    `AdGuardHome.yaml` starts in first run and answers no DNS until the
    `dns` stack's setup configures it (gateway.md §1, declarative/dns.md
    §3).
-   **The proxy's ACME account.** The declared `Caddyfile` names the
    contact the account already carries, which is the key the proxy
    loads it by; that storage is what the window carried across, and a
    different address would have registered a new account and left the
    old one behind. The *certificates* in it were for the names the old
    proxy served, so a fresh issuance at first start was expected — see
    §5, which checks that the issuance **succeeded**, not that none
    happened.

Both are why the window covered all three machines at once: a partial
move followed by a push would have left whichever machine had not moved
without its state.

## 2. What moves, and what does not

-   **Every machine directory is replaced.** `/data/custom/machines/<name>`
    is the root filesystem tree itself today; under the declaration that
    path is the machine's own directory, holding `rootfs/`, its digest
    marker, `state/`, `initial-state/` where the machine has one, the
    `<name>.nspawn` settings, the content stamp, and the files the
    machine mounts (gateway.md §1.1). What makes it a machine to the
    boot chain is the settings file: nothing on the device is handed a
    list. The whole of today's `machines/` is moved aside in
    one rename, which takes the three live trees and the three `.old`
    rollback copies the retiring push mechanism left beside them — about
    370 MB — with it. Size does not decide the cost: every move in §4 is
    a rename inside `/data`, so it is a directory entry rewritten and not
    bytes copied.
-   **The resolvers' state moves whole**: `/data/adguard-alice` and
    `/data/adguard-bob` become `machines/<name>/state`. The in-container
    path does not change — the image is started against `/data/adguard`
    either way, and it is the bind that moves.
-   **The proxy's state is the data half alone**: `/data/caddy/data`,
    which holds `caddy/acme` and `caddy/certificates`, becomes
    `machines/caddy/state` and is bound at `/var/lib/caddy`. What stays
    behind as residue is the rest of `/data/caddy` — `config/`,
    `secrets/` and `resolv.conf` — because the `Caddyfile`, the ACME
    token and the resolver file are all rendered mounted files of the
    machine now (gateway.md §1).
-   **The overlay member has nothing to move.** It is net-new on this
    device; its identity is minted by its first start, and reading it is
    the ceremony's next step (gateway.md §2.5).
-   **The old settings files are replaced, not merged.**
    `30-nspawn-units.sh` mirrors each machine's `<name>.nspawn` into
    `/etc/systemd/nspawn` and removes what has no source there, so the
    three files gw-config pushed are overwritten by the first push. They
    are removed by hand in §4 anyway, because between the stop and the
    push they are the only thing that would still describe a machine.
-   **The routing configuration is the site's BGP configuration, and
    the push creates it.** The site holds none before the push, so the
    push drops no session: this is the site's first BGP configuration,
    not a replacement for one (gateway.md §1.3). The firmware starts the
    routing suite as the controller's children once the configuration
    is on the site, and nothing on the device is written for it. **No
    session comes up until the worker VM exists** to peer with: the
    declared peer is held and nothing answers, which is the expected
    state rather than a fault.

    **That the suite comes back after a reboot is read only after
    one**, which the push cannot show and which nothing here schedules:
    the device reboots for a firmware update, which a person installs
    by [operations.md](../operations.md) §2.10. That runbook's step 11
    reads the peer after the boot: the daemon holding it then is the
    controller starting the suite at boot.

## 3. Before the window opens

-   **`physical` is under its own passphrase.** `credentials derived
    physical-passphrase re-encrypt` has moved it and `credentials
    derived sync --only physical-passphrase` has pushed the passphrase
    into its Environments (credentials.md §4). The move comes before
    `physical`'s first `up`, which step 3 is: the state backend keeps
    every checkpoint written before a move, readable under the stack
    passphrase (credentials.md §1 rule 6). `ci-stack` opens the stack
    under that passphrase alone.
-   **The legacy vhost census has landed.** The declared `Caddyfile`
    serves the controller console and the two resolver interfaces; the
    live one serves eleven names under `lan.ucw.phd` whose apps migrate
    in Waves B–D (cluster/migration.md §2). Those rows are carried into
    the declaration, so the cutover is not a user-visible regression
    (Aetf/kluster-ops#155, ruled; #163 builds it). Without them on the
    branch being applied, the window takes those names down for weeks.
-   **The package set is installed already.** The push's first act is
    `10-packages.sh`, which exits without doing anything when
    `systemd-container`, `libnss-mymachines`, `skopeo`, `umoci` and
    `rsync` are all present, and fails the push when apt cannot reach
    the internet and the offline cache cannot satisfy them — *after* the
    machines have been stopped and moved. Installing them in advance
    takes that failure out of the window: `apt-get update && apt-get
    install -y systemd-container libnss-mymachines skopeo umoci rsync`,
    on any day before it. The update is part of the line, as it is of
    `10-packages.sh`: the device keeps no apt lists, so an install alone
    finds neither `skopeo` nor `umoci`. `rsync` is there today, from gw-config's own package
    script, and stays in the set for the backup pull (gateway.md §1.6).
    The pull probe below needs `skopeo` and `umoci` in place.
-   **The ACME token is minted and committed**: `credentials derived
    cloudflare-gateway-acme mint` has run and the `physical` stack file
    carrying the token is committed (credentials.md §3). The proxy comes
    up with no way to renew otherwise.
-   **`gatewayBootstrapHost` is set to a literal LAN address of the
    device — never a name — and committed** (gateway.md §2.5). This
    commit makes CI's `physical`
    jobs fail until the ceremony's last step unsets it again: continuous
    integration reaches the site over the overlay and has no route to the
    LAN, and an unreachable device fails the whole `physical` preview by
    design (gateway.md §3). Nothing applies the stack unattended in the
    meantime; the operator's session is the only one that can.
-   **The bootstrap address answers, and it is an address.** A name
    would be unresolvable at the only moment the key is read: §4 stops
    everything on the LAN that answers for one. Confirm the value the
    push will dial, from the workstation, on any day before:

    ```sh
    ADDR=<the committed gatewayBootstrapHost>
    ssh "root@$ADDR" true                                       # the shell door
    curl --noproxy '*' -skS -o /dev/null -w '%{http_code}\n' "https://$ADDR/"  # the controller door
    ```

    The value is bound once and used twice on purpose: the knob takes
    whichever of the device's legs the workstation reaches
    (gateway.md §2.5), so a check that spells an address of its own
    can pass on a box the window will never dial. Both doors are the
    same device behind two ports, so what the window needs is one
    address that answers on both — any status code from the second,
    since what is being tested is that something terminates there.
    The two probes below dial the same `ADDR`. They need the value
    `ADDR` will hold, not its commit, and are best run before it.
-   **The device pulls a pinned image the way the push does.** Each
    machine's root filesystem in step 3 is two commands on the device,
    and the window is otherwise the first time either runs there: the
    provider's `pull_script` and `unpack_script`
    (`providers/device_files/provider.py`) spell their flags from the
    manual pages of the releases the device's distribution ships —
    `skopeo` 1.2.2, `umoci` 0.4.7 — and the copy leans on
    `/etc/containers/policy.json` without naming it. The probe runs
    both invocations as the provider builds them, against one of the
    gateway's pins, into a scratch path under `/data`, over the same kind of
    session the provider opens — a command handed to `ssh`, with no
    terminal. From the checkout root, in the session that bound `ADDR`,
    with the packages above installed:

    ```sh
    IMAGE=$(sed -n 's/^ *versions:image-gateway-zerotier: \(.*\):[^:@/]*\(@sha256:[0-9a-f]*\)$/\1\2/p' Pulumi.yaml)
    echo "$IMAGE"       # <repository>@sha256:<digest>, tag dropped as the provider drops it;
                        # an empty line means the pin did not parse
    T=/data/kluster-probe/rootfs
    ssh "root@$ADDR" cat /etc/containers/policy.json
    time ssh "root@$ADDR" "mkdir -p $T.kluster-oci && skopeo copy --quiet docker://$IMAGE oci:$T.kluster-oci:pinned"
    ssh "root@$ADDR" "umoci raw unpack --image $T.kluster-oci:pinned $T.kluster-unpacking && ls $T.kluster-unpacking"
    ssh "root@$ADDR" rm -rf /data/kluster-probe
    ```

    It passes on three readings. The policy file names a `default` of
    `insecureAcceptAnything`, the permissive default that `skopeo`'s
    dependency `golang-github-containers-common` ships. The copy exits
    zero, prints nothing, and takes seconds. Step 3 pulls the proxy's
    image and the first resolver's at the same time over this uplink,
    and each later resolver's only once every file of the resolver
    before it has landed (gateway.md §1.1). It holds each pull to one
    command under the session's `DEFAULT_TIMEOUT`
    (`providers/device_files/ssh.py`), and a pull that shares the uplink
    is slower than this copy alone, so a copy here that takes a
    noticeable fraction of that bound is step 3's pulls running out of
    it.
    And the unpack exits zero with `ls` listing a root filesystem's top
    level — `etc`, `usr` and the rest — rather than a `config.json`
    beside a `rootfs`, which is the runtime bundle that `umoci unpack`
    writes and the provider's `raw` subcommand exists to avoid.

    Each failure has one meaning. `command not found` is the packages
    item above not yet run. A usage error from either tool — a flag, a
    subcommand or a reference shape the release does not know — is the
    provider's command shape not fitting the device, and it is fixed in
    `pull_script` or `unpack_script` before the window; nothing else in
    the design moves. A copy refused by its signature policy, or failing
    because the policy file is missing, is the one input to the copy
    that the provider never names: it passes neither `--policy` nor
    `--insecure-policy`, so the file or the provider changes before the
    window. A copy that cannot reach the registry is
    the device's own resolution or outbound HTTPS failing with its
    resolvers **up**, which the window, with them down, cannot improve
    on. And a copy that takes minutes is step 3's concurrent pulls
    exceeding that bound, after the state has already moved.

    The last line is the cleanup, and all of it: the path is the
    probe's own, and no machine, unit or declaration names it. Between
    the unpack and that line the image sits on the device in two forms,
    which is the same peak each of step 3's pulls reaches.
-   **The controller round-trips the firewall's resource shapes.**
    Step 3 is otherwise the first time the bridged filipowm/unifi
    provider writes to this controller: the targeted apply creates the
    cluster zone and the zone policies, and the orders that rank them
    through the controller's API (gateway.md §4.2). It creates no port
    forward: the census's one forward waits for qbittorrent to move
    onto the worker (gateway.md §4.2 rule 6). The zone-policy
    resource is marked experimental upstream, and whether it
    round-trips — create, a clean
    preview, delete — decides which provider declares the rules
    (declarative/physical.md §6). A window that finds out has already
    moved the machines' state, so the answer comes from scratch objects
    beforehand.

    The probe is a throwaway Pulumi project with a file backend of its
    own, in the form framework/testing.md §5.1 gives a scratch probe,
    run in the stack's own `.venv` so that the SDK — and with it the
    provider release the engine resolves — is the one the stack pins.
    Its provider is built by `controller_provider`
    (`components/gateway/unifi.py`), the function `SiteFirewall` builds
    its own with, from the same key in the `physical` stack's
    configuration, at the same `ADDR`. That includes the connection's
    posture: the controller's certificate is not verified, because it
    names none of the addresses the program dials and the provider can
    pin nothing, and what that exposes is recorded in architecture.md
    §4.1. It declares a zone of its own
    with no network in it, standing in for the cluster zone; two address
    groups of each family, one to source from and one to send to, as the
    census's IoT and pool groups are; and the policies. **Every zone pair
    the census declares a policy on with the cluster zone on one side
    gets an allow**, each setting the
    return flag `SiteFirewall` sets on that pair, through the same
    `return_flag` (`components/gateway/unifi.py`) — none toward External,
    where the controller refuses it, and set everywhere else. Out of the
    scratch zone to External they come in the census's shapes: zone to
    zone in both families, and per family a subnet source, named through
    its group, to a literal address with a port; beside them, per family,
    the same source to a group as a drop. Then an order on every pair it
    declares a policy on, built by `policy_order`, the function
    `SiteFirewall` builds its own with, and a forward of an unused WAN
    port to the worker's address. Each is named `kluster-probe` in the
    console. Each order depends on the allow whose `(Return)` lands on
    its pair, where there is one, so that policy is on the pair when the
    order runs. The census pairs of stock zones, Internal to External
    and External to Gateway, carry no probe policy and no probe order: a
    census pair holds no custom policy but the census's (gateway.md
    §4.2), and the census's own are there once the window has run. The
    readings below read Internal to External's, unchanged. The
    addresses are the documentation ranges, `192.0.2.0/24` and
    `2001:db8::/32`. Every policy has the scratch zone on one
    side, and a zone holding no network neither sends nor receives
    traffic, so nothing they say matches anything. The forward is
    open for the minutes the probe takes, to an address nothing answers
    on before the worker exists. The cluster VLAN's network object is not probed:
    a scratch network is a live VLAN on the gateway rather than an inert
    object, so that creation stays the window's.

    Confirm in the console that no port forward uses 49999; if one
    does, pick another unused port for `PORT` below. Then, from the
    checkout root, in the session that bound `ADDR`:

    ```sh
    PROBE=$PWD/.claude/unifi-probe
    PULUMI=$(mise which pulumi)
    probe() {
        (cd "$PROBE" && PULUMI_BACKEND_URL="file://$PROBE/state" PULUMI_HOME="$PROBE/home" \
            PULUMI_CONFIG_PASSPHRASE=probe "$PULUMI" "$@")
    }
    mise x uv -- uv sync
    mkdir -p "$PROBE/state"
    cat > "$PROBE/Pulumi.yaml" <<'EOF'
    name: unifi-probe
    runtime:
      name: python
      options:
        toolchain: uv
        virtualenv: ../../.venv
    EOF
    cat > "$PROBE/__main__.py" <<'EOF'
    import pulumi
    import pulumi_unifi as unifi

    from kluster import conventions
    from kluster.components.gateway import url_host
    from kluster.components.gateway.unifi import (
        ZONE_EXTERNAL,
        ZONE_INTERNAL,
        Zone,
        controller_provider,
        policy_order,
        return_flag,
    )

    NAME = 'kluster-probe'
    PORT = '49999'  # a WAN port no forward on the controller uses
    site = conventions.gateway.UNIFI_SITE
    config = pulumi.Config()

    # The construction SiteFirewall builds its own provider with.
    api_url = f'https://{url_host(config.require("gatewayHost"))}'
    provider = controller_provider(f'{NAME}-unifi', api_url=api_url, site=site)
    opts = pulumi.ResourceOptions(provider=provider)
    invoke = pulumi.InvokeOptions(provider=provider)
    external = unifi.get_firewall_zone_output(name=ZONE_EXTERNAL, site=site, opts=invoke).id
    internal = unifi.get_firewall_zone_output(name=ZONE_INTERNAL, site=site, opts=invoke).id

    # Stands in for the cluster zone.
    zone = unifi.FirewallZone(f'{NAME}-zone', name=NAME, site=site, opts=opts)
    group_v4 = unifi.FirewallGroup(
        f'{NAME}-group-v4', name=f'{NAME} v4', type='address-group', members=['192.0.2.0/24'],
        site=site, opts=opts,
    )
    group_v6 = unifi.FirewallGroup(
        f'{NAME}-group-v6', name=f'{NAME} v6', type='ipv6-address-group', members=['2001:db8::/48'],
        site=site, opts=opts,
    )
    # A zone policy's `ips` takes single addresses, so a subnet source is a group too.
    source_v4 = unifi.FirewallGroup(
        f'{NAME}-source-v4', name=f'{NAME} source v4', type='address-group', members=['192.0.2.0/25'],
        site=site, opts=opts,
    )
    source_v6 = unifi.FirewallGroup(
        f'{NAME}-source-v6', name=f'{NAME} source v6', type='ipv6-address-group',
        members=['2001:db8:1::/64'], site=site, opts=opts,
    )
    Source = unifi.FirewallZonePolicySourceArgs
    Destination = unifi.FirewallZonePolicyDestinationArgs
    # The return flag SiteFirewall sets on an allow to each destination.
    to_external = return_flag('ALLOW', Zone.EXTERNAL)
    to_internal = return_flag('ALLOW', Zone.INTERNAL)
    to_cluster = return_flag('ALLOW', Zone.CLUSTER)

    # The scratch zone to External.
    wide = unifi.FirewallZonePolicy(
        f'{NAME}-wide', name=f'{NAME} wide', description=NAME, action='ALLOW', ip_version='BOTH',
        protocol='all', source=Source(zone_id=zone.id), destination=Destination(zone_id=external),
        auto_allow_return_traffic=to_external, enabled=True, opts=opts,
    )
    literal_v4 = unifi.FirewallZonePolicy(
        f'{NAME}-literal-v4', name=f'{NAME} literal v4', description=NAME, action='ALLOW',
        ip_version='IPV4', protocol='tcp', source=Source(zone_id=zone.id, ip_group_id=source_v4.id),
        destination=Destination(zone_id=external, ips=['192.0.2.200'], port=443),
        auto_allow_return_traffic=to_external, enabled=True, opts=opts,
    )
    literal_v6 = unifi.FirewallZonePolicy(
        f'{NAME}-literal-v6', name=f'{NAME} literal v6', description=NAME, action='ALLOW',
        ip_version='IPV6', protocol='tcp', source=Source(zone_id=zone.id, ip_group_id=source_v6.id),
        destination=Destination(zone_id=external, ips=['2001:db8:2::1'], port=443),
        auto_allow_return_traffic=to_external, enabled=True, opts=opts,
    )
    grouped_v4 = unifi.FirewallZonePolicy(
        f'{NAME}-grouped-v4', name=f'{NAME} grouped v4', description=NAME, action='BLOCK',
        ip_version='IPV4', protocol='all', source=Source(zone_id=zone.id, ip_group_id=source_v4.id),
        destination=Destination(zone_id=external, ip_group_id=group_v4.id), enabled=True, opts=opts,
    )
    grouped_v6 = unifi.FirewallZonePolicy(
        f'{NAME}-grouped-v6', name=f'{NAME} grouped v6', description=NAME, action='BLOCK',
        ip_version='IPV6', protocol='all', source=Source(zone_id=zone.id, ip_group_id=source_v6.id),
        destination=Destination(zone_id=external, ip_group_id=group_v6.id), enabled=True, opts=opts,
    )
    # The scratch zone to and from Internal, and into it from External.
    zone_internal = unifi.FirewallZonePolicy(
        f'{NAME}-zone-internal', name=f'{NAME} zone internal', description=NAME, action='ALLOW',
        ip_version='BOTH', protocol='all', source=Source(zone_id=zone.id),
        destination=Destination(zone_id=internal), auto_allow_return_traffic=to_internal,
        enabled=True, opts=opts,
    )
    internal_zone = unifi.FirewallZonePolicy(
        f'{NAME}-internal-zone', name=f'{NAME} internal zone', description=NAME, action='ALLOW',
        ip_version='BOTH', protocol='all', source=Source(zone_id=internal),
        destination=Destination(zone_id=zone.id), auto_allow_return_traffic=to_cluster,
        enabled=True, opts=opts,
    )
    external_zone = unifi.FirewallZonePolicy(
        f'{NAME}-external-zone', name=f'{NAME} external zone', description=NAME, action='ALLOW',
        ip_version='IPV6', protocol='tcp_udp', source=Source(zone_id=external),
        destination=Destination(zone_id=zone.id, ips=['2001:db8:2::1'], port=443),
        auto_allow_return_traffic=to_cluster, enabled=True, opts=opts,
    )
    # The construction SiteFirewall builds its own orders with. The last column is
    # the allow whose `(Return)` lands on the pair.
    for pair, source, destination, policies, derives in (
        ('order', zone.id, external, (wide, literal_v4, literal_v6, grouped_v4, grouped_v6), [external_zone]),
        ('order-zone-internal', zone.id, internal, (zone_internal,), [internal_zone]),
        ('order-internal-zone', internal, zone.id, (internal_zone,), [zone_internal]),
        ('order-external-zone', external, zone.id, (external_zone,), []),
    ):
        policy_order(
            f'{NAME}-{pair}', api_url=api_url, site=site, source_zone_id=source,
            destination_zone_id=destination, policies=policies,
            opts=pulumi.ResourceOptions(depends_on=derives),
        )
    unifi.PortForward(
        f'{NAME}-forward', name=NAME, port_forward_interface='wan', protocol='tcp_udp', src_ip='any',
        dst_port=PORT, fwd_ip=str(conventions.HOMELAB_NODE_IPV4), fwd_port=PORT, site=site, opts=opts,
    )
    EOF
    probe stack ls --all       # an empty table: the backend in hand is the probe's own
    probe stack init probe
    probe config set gatewayHost "$ADDR"
    mise x uv -- uv run ci-stack physical config get unifiApiKey | probe config set --secret unifiApiKey
    JQ=$(mise which jq)
    unifi_v2() {    # one read of the controller's v2 API; the key goes on stdin, never the command line
        mise x uv -- uv run ci-stack physical config get unifiApiKey | sed 's/^/X-API-KEY: /' |
            curl --noproxy '*' -fsSk -H @- "https://$ADDR/proxy/network/v2/api/site/default/$1"
    }
    pair_of() {     # every policy from zone $1 to zone $2, whole, as the controller holds it
        unifi_v2 firewall-policies | "$JQ" --argjson zones "$(unifi_v2 firewall/zone)" --arg s "$1" --arg d "$2" '
            ($zones | map({(.name): ._id}) | add) as $id
            | map(select(.source.zone_id == $id[$s] and .destination.zone_id == $id[$d]))'
    }
    ranks() {       # its custom policies by rank, and where the predefined ones start
        pair_of "$1" "$2" | "$JQ" -r '
            (map(select(.predefined)) | min_by(.index) | .index) as $p
            | map(select(.predefined | not)) + [{index: $p, boundary: true}] | sort_by(.index)[]
            | if .boundary then "predefined from \(.index)" else "\(.index)\t\(.enabled)\t\(.action)\t\(.name)" end'
    }
    returns() {     # every `(Return)` on the pair, with each field that says what it is
        pair_of "$1" "$2" | "$JQ" 'map(select(.name | endswith(" (Return)")))'
    }
    site_pair() {   # the census pair of stock zones the readings compare
        ranks Internal External
    }
    ```

    The key is read out of `physical`'s configuration through
    `ci-stack`, under that stack's own passphrase. `unifi_v2` reads it
    the same way and hands it to `curl` as a header on standard input, so it is in no command
    line and is printed nowhere; `-k` is the provider's own posture
    (`ALLOW_INSECURE`), for the reason architecture.md §5.1 gives.

    The rest runs one line at a time, because each reads the result of
    the one before it — above all, `rm -rf` runs only once `destroy`
    has succeeded or its leftovers are gone by hand (below). `probe up`
    runs with `--continue-on-error`, so every resource whose
    dependencies were created is attempted: one refusal does not hide
    whether the others apply, which is what tells the failure rows
    apart:

    ```sh
    site_pair | tee "$PROBE/pair-before"      # the rows of `iot-pool-order`, before the probe exists
    probe up --continue-on-error   # read the plan before confirming it; one refusal hides no other
    site_pair | tee "$PROBE/pair-up"          # the same rows: the probe has nothing on this pair
    ranks kluster-probe External | tee "$PROBE/scratch-up"
    returns kluster-probe External | tee "$PROBE/returns-external"
    returns kluster-probe Internal | tee "$PROBE/returns-zone-internal"
    returns Internal kluster-probe | tee "$PROBE/returns-internal-zone"
    probe up --replace "$(probe stack export | "$JQ" -r '.deployment.resources[] | select(.urn | endswith("::kluster-probe-wide")) | .urn')"
    ranks kluster-probe External | cut -f2- | diff <(cut -f2- "$PROBE/scratch-up") -
    probe preview --refresh --expect-no-changes
    probe destroy --remove
    site_pair | tee "$PROBE/pair-destroyed"   # the same rows
    rm -rf "$PROBE"
    ```

    `probe` is the scratch form rather than a convenience: the binary
    `mise which` names, with the backend, the plugin home and a
    passphrase of the probe's own set in the same command, so no run of
    it can land in the live backend. Its first run downloads, into
    that home, the plugins the SDKs in `.venv` name.

    It passes on these readings. `probe up` plans the stack, its
    provider and one create for each resource the program declares —
    the zone, the groups, the policies, the orders and the forward — and
    nothing else, and applies every one, each order while the `(Return)`
    of the allow it depends on is on its pair. That settles that the
    custom policies, which an order sends, are the whole of what the
    controller requires of a batch. `--replace` applies, and the diff
    after it is empty: the census's own edit, the replacement on the
    pair beside its original, reaches the order and leaves the rank as
    it was. The refreshed preview exits zero proposing no change: every field the
    controller reads back is the value declared, and no order finds its
    pair drifted. And `destroy` deletes every one of them, after which
    the console holds nothing named `kluster-probe`.

    **The pair readings pass when the pair holds what the census
    declares and nothing else.** `pair-before`, `pair-up` and
    `pair-destroyed` are one reading: the rows of `iot-pool-order`, in
    the row's order, and then the `predefined from` line. `scratch-up`
    holds the scratch pair's listed policies in the order's order above
    its `predefined from`. Deleting an order sends nothing to the
    controller, there being no operation that undoes one.

    **`returns` is how the controller presents a `(Return)`**, which the
    order reads as no drift: each entry reads `predefined: true`, its
    `index` at that pair's `predefined from`, and `connection_state_type`
    `RESPOND_ONLY`. Those three fields of each entry are recorded with
    the readings. The same helper reads the census's own with no probe
    at all, `returns Internal kluster` and `returns kluster Internal`.
    One that reads `predefined: false` is the refused-order row of the
    table below.

    **A policy the census does not own is refused, and a refresh says
    so.** After the refreshed preview and before `probe destroy`, add a
    custom policy named `kluster-probe foreign` on the scratch zone to
    External in the console, matching a documentation address:

    ```sh
    probe preview --refresh --diff  # one update, the scratch order's; `drift` names the policy
    probe up --refresh              # refused, naming the policy, which stays where it is
    ```

    Then delete it in the console, and `probe preview --refresh
    --expect-no-changes` exits zero. In the console, rank `kluster-probe
    literal v4` first on that pair: a refreshed preview proposes the
    same one update, and `probe up --refresh` ranks it back.

    Paste the readings into the issue that records the probe before
    `rm -rf` removes them; that issue is in the private operations
    repository.

    What a failure means depends on where it lands:

    -   **401 or 403, on the lookup of `External` or on the first
        create.** The key, not the resources: it is not the dedicated
        administrator's, or that administrator cannot manage the
        network; the fallback would be refused the same way. The key is
        re-recorded (`credentials derived unifi record`, credentials.md
        §3) and the probe runs again.
    -   **A policy refused with `Firewall policy create respond traffic
        not allowed`.** The return flag on a pair where the controller
        already holds a return policy of its own. As the controller was
        read on 2026-11-05 (Aetf/kluster-ops#709) that is every pair
        toward External, and the probe sets no flag there, so a refusal
        now means the rule has moved. The field is the
        refusal, not the resource: the answer is `return_flag` in the
        component, which the probe's flags come from, with its reason in
        gateway.md §4.2, and the probe runs again.
    -   **An order refused naming a policy on its pair as one the census
        does not own.** Every order here is on a scratch pair, which
        holds only the probe's policies, so what it names was made on
        that pair in the console: it is deleted there, and the probe runs
        again. Named `… (Return)`, it is the controller presenting the
        derivative of an allow as a custom policy, against what the
        order reads it as: the provider then has to carry it in the
        batch, and what the order applied to waits on that change.
    -   **An order refused with `Should include firewall policy in batch
        update`.** The controller wants something listed that the
        order's read of the pair did not show as custom. The fallback
        below drives the same API and would meet the same refusal, so
        the answer is in `kluster.providers.unifi_zone_policy_order`,
        and the window waits on it.
    -   **An order failing its read-back, naming what the pair ranks
        first.** The controller took the batch and did not rank the list
        ahead of the predefined policies. In the window `iot-pool-order`
        would leave `iot-pool-v6` behind the pair's predefined accept. It
        is filed, and the window waits on it.
    -   **`--replace` refused.** A create refused naming the policy's
        name is the controller wanting policy names unique: the census's
        policies then take `delete_before_replace`, as its groups do. A
        refusal at the order is the batch failing on the census's own
        edit, which is the order's defect and is filed.
    -   **The zone, a group or a policy refused, or a delete
        refused.** The resources the rules are made of do not
        round-trip on this controller's release — the case
        architecture.md §5.1 records a fallback for: a
        `UnifiFirewallPolicy` resource on the device-files provider,
        driving the controller's API directly. That resource is not
        built: at the window the controller took the census's
        resources, with its policies ranked ahead of the predefined ones
        (`kluster-ops#75`).
    -   **The refreshed preview proposes a change.** The diff names the
        field. A field the controller reads back as another spelling of
        the same value is answered in the component, by declaring that
        spelling, and the probe runs again; a field whose value the
        controller does not keep is the round trip failing, as above.
    -   **The forward refused.** A refusal of the request itself is the
        port-forward endpoint not taking writes on this release, and
        the fallback above is for zone policies only: nothing in the
        design answers it, so it is filed for a ruling before Wave D,
        the first apply that writes the forward — the window's run
        declares none. A refusal that names the destination as outside
        every network is the controller wanting the cluster VLAN in
        place first. The forward's first apply comes waves after the
        window has made the network, so this one blocks nothing; it is
        still filed, because the component gives the forward no
        dependency on the network, and an apply that declares both at
        once would meet it. A refusal naming a conflict with an
        existing forward is the probe's port choice, not the endpoint.
    -   **The program fails before any row is planned.** That is the
        probe's own setup — the `.venv`, the configuration — and
        says nothing about the controller.

    Cleanup after a failure is the same `probe destroy --remove` and
    `rm -rf`; whatever `destroy` cannot delete is removed in the console
    by its `kluster-probe` name before the directory goes. The directory
    goes in every case: the probe's configuration and its state history
    hold the controller's key under a passphrase anyone can read above.
-   **The workstation running step 3 resolves through something other
    than alice and bob.** Both are down for the whole of §4, and the
    run dials by name: the stack program reads the account's
    availability and fault domains off the cloud API before it
    declares the gateway, targeted or not; step 3's targeted run reads
    the overlay network off ZeroTier Central for its adoption
    (gateway.md §2.5 step 1); and step 5 reaches Central again,
    Backblaze and the Talos image factory as well. What the
    run does *not* need a resolver for is the short list of endpoints
    this program deliberately spells as addresses — the state backend
    (state-backend.md), the libvirt session at the homelab host's
    overlay address, and the device itself at `gatewayBootstrapHost`.
    Confirm before starting:

    ```sh
    resolvectl dns    # no link may name 10.0.5.3, 10.0.5.4,
                      # fd1a:665f:8bcb:5::a00:503 or fd1a:665f:8bcb:5::a00:504
    ```

    `resolvectl dns` rather than `resolvectl status`: the latter is
    hundreds of lines on a workstation with many links, its `Global:`
    block names an upstream that says nothing about the per-link
    servers below it, and the LAN's pair can sit a hundred lines down
    where nobody reading the top of the output will see it. Both
    families are listed because the leases hand the pair out over
    IPv6 as well, and two IPv4 literals do not exclude those.

    Then the reading that does not depend on knowing every way a
    resolver can be configured: with both machines stopped, a lookup
    from this workstation still answers. It is taken inside the
    stopped span the next check opens, which is why that span covers
    the device and the workstation together rather than each opening
    one of its own. **The cache is flushed first**, and that is not
    hygiene: where `/etc/resolv.conf` names a local stub at
    `127.0.0.53`, a name already in the stub's cache is answered from
    it regardless of whether the upstream behind it is reachable — so
    the unflushed reading goes green on exactly the workstation this
    check exists to catch. A workstation that took its resolver from
    the LAN's own DHCP fails the flushed one, and fails every lookup
    of the window from step 1 onward with no resolver left to fall
    back on. Which workstation step 3 runs from is therefore a choice
    made before the window, not during it.
-   **The device still resolves with its resolvers stopped.** The
    root filesystems `skopeo` pulls in step 3 resolve the way every
    ordinary program on the device does — through whatever
    `/etc/resolv.conf` names, and through the device's own forwarder
    only if that is what it names. Two readings settle it, and the
    second shares its stopped span with the workstation's above — a
    sequence of pastes rather than one script, because the device and
    the workstation have to be read while the same pair of containers
    is down. **That span is the LAN's own DNS, stopped outside the
    window**, so it lasts the seconds the readings take and not the
    time it takes to find the other terminal: have both sessions open
    before the first paste.

    ```sh
    # on the device, first and on its own
    cat /etc/resolv.conf    # nameserver 127.0.0.1, and no other nameserver line

    # on the device: open the span
    for m in adguard-alice adguard-bob; do
        systemctl stop "systemd-nspawn@$m.service"
    done

    # on the workstation, while they are down
    resolvectl flush-caches && dig ghcr.io +short

    # on the device, while they are down
    COLD=ghcr.io    # or any public name, if this check has run before
    getent hosts "$COLD"

    # on the device, once both readings are in
    for m in adguard-alice adguard-bob; do
        systemctl start "systemd-nspawn@$m.service"
    done
    ```

    `getent hosts` rather than a dig at a chosen server: a dig that
    names `127.0.0.1` proves the forwarder answers, which is not the
    question — a `resolv.conf` naming one of the machines would leave
    that dig green and every pull in the window red. The device caches
    answers too, so a name it has been asked for before can come back
    from that cache while the upstream behind it is the pair that is
    down. **The way past that is a name it has never been asked for.**
    No cache can hold one, so nothing about what the device's cache
    keeps, or for how long, has to be known to trust the reading.
    `ghcr.io` is the faithful choice on a first run, because it is the
    name the pulls themselves resolve; it stops being cold the moment
    this check has used it, so a repeat run picks some other public name
    — one under no domain this site answers for itself. That condition
    is what keeps a substitute as good as the original: a cold name
    outside the site's own domains can be answered only by a live
    upstream, and `getent` reaches it by the path the pulls take.

    An answer to a name the device has not been asked for before means
    §4's pulls proceed with the LAN dark. No answer means the path
    those tools take ends at the resolver pair, and the window does
    not open until that is changed: the pulls would fail inside it,
    after the state has already moved.
-   **The flow rules have passed on a scratch network**: gateway.md
    §2.4.1. It runs before the window because the run with no targets,
    the last of step 5's, writes the composed program to
    every member, the household's devices among them, so a rule that
    misbehaves is found on stand-ins rather than on them.
-   **The window's targeted apply has been previewed.** Step 3 runs
    `pulumi up` against the gateway's resources and what the overlay
    network's adoption depends on, named by URN. Those URNs are derived
    from the component declarations (`stacks/physical.py`,
    `components/gateway/`, `components/overlay/`) rather than read off an
    applied stack, because nothing has ever applied this one — so they
    are confirmed by a preview, which costs nothing and needs no window:

    ```sh
    mise x uv -- uv run ci-stack physical preview \
        -t 'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway::kluster' \
        -t 'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$**::**' \
        -t 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay::kluster' \
        -t 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/identity:Identity::*'
    ```

    The first two targets are the gateway. The other two are there
    because the overlay network is adopted by this run whether it is
    targeted or not, and an import is held to every resource it
    depends on, its parent among them (framework/pulumi.md §1.4). The
    network's parent is the `Overlay` component, and its flow rules are
    rendered over the node addresses of the CI identities the overlay
    mints, so the component and the identities are targeted. A `*`
    stands for one URN segment, so the last target takes every identity
    the overlay mints, a roster entry added later included, and no
    member. The network itself stays out of the targets: it is read
    into state and planned as it stands, and the run with no targets is
    the one that updates it (gateway.md §2.5 step 3).

    What it must show is the gateway's own resources and, beside them,
    the network's adoption and what it depends on. The gateway's
    resources are the persistence layer, the nspawn runtime, the four
    machines, the routing session, the authorized key and the
    controller-side firewall. The adoption's rows are a `+` on
    `kluster:overlay:Overlay kluster`, a `+` on each
    `zerotier:index:Identity`, and a single `=` on
    `zerotier:index:Network kluster-network`, which the CLI prints with
    `import` after it: the overlay network read into state at Central's
    current values. The
    stack and the explicit providers are planned beside them, as in
    every targeted run. Nothing else: no cloud instance, no overlay
    member, no bucket, no worker VM, and no `~` on the network. None of
    the adoption's rows changes anything at Central. The component is a
    record in state, an identity is a key pair generated on the
    workstation, and the `=` is a read.

    Three other readings:

    -   **A refusal naming a URN**,
        `depends on '<urn>' which was was not specified in --target list`,
        is a dependency of the adoption that the targets miss. The window
        does not open on it. The `up` would not refuse the same way: it
        runs the import first, writes a checkpoint recording the network
        beside a parent or a dependency the run never created, and fails
        on that checkpoint, which every later command then refuses to
        load (framework/pulumi.md §1.4).
    -   **On a window retried after §6**, the stack already records
        everything the earlier step 3 created that §6 does not delete,
        the controller-side firewall and the adoption among it, and each
        of those plans no row. So the `+` on the component, a `+` on an
        identity or the `=` on the network can be missing, each one for
        a resource `ci-stack physical stack --show-urns` already lists, and the
        preview still passes; a step 3 that went red partway can
        leave any part of the adoption behind, the identities without
        the network included, since the import waits on the identities'
        outputs. The rest of the criterion holds as written: no member,
        no `~` on the network, and nothing else outside the gateway.
    -   **A preview that matches nothing, or that plans the whole
        stack,** means the targets do not select what they were derived
        from; the window then runs `pulumi up` with no targets at all and
        takes the risk gateway.md §2.5 sets out.
-   **The host jobs that read the device are in place**
    (gateway.md §1.6), on the homelab host:
    -   the homelab-ops pin in yadm's mise configuration names the
        commit that carries `check-gateway` and `gateway-backup-pull`;
    -   `gateway-backup.timer` is enabled and has run once, and its
        first copies are committed under `~/.config/gw-backups`;
    -   `gw-backup.timer`, its units and the old pull script are gone;
    -   `check-gateway.timer` is installed and disabled.

    ```sh
    systemctl --user list-timers gateway-backup.timer check-gw.timer autodeploy-containers.timer  # each with a next run
    systemctl --user is-enabled check-gateway.timer  # disabled
    systemctl --user cat gw-backup.timer             # no files found
    ```

    The new jobs carry new names so that the window moves no pin. A pin
    move runs yadm's `projects:sync`, which rebuilds the host's
    container images and restarts the services built from them: work
    for an ordinary day, not for a 30-minute window or a rollback. The
    pull reads the device on either layout, so it runs across the window
    and is in no step of it; the old check is what step 0 stops, and
    `check-gateway` takes over from it at the end of §5.
-   **The gateway's pins are no older than what the device runs.**
    Until step 0 stops it, the reconciler deploys the `main` branch of
    homelab-containers to the device (§4 says how), so a merge there
    puts the machines ahead of the build `Pulumi.yaml` pins, and step 3
    would then replace each tree with an older one. The reading holds
    every `versions:image-gateway-*` pin's source commit against the
    commit the reconciler last deployed for the same machine: the
    stamp `<member>.deployed` in the reconciler's state directory
    (homelab-ops `bin/autodeploy-containers`), where `<member>` is what
    the key's name ends in. The stamps are the reconciler's own record:
    a deploy run by hand moves none of them, so after one the reading
    can say `holds` while the device runs a newer tree than the stamp
    names. A target deployed by hand is deployed again from the commit
    its stamp names before the reading is taken, and from this reading
    until step 3 the gateway's targets are deployed by the reconciler
    alone. On the homelab host, from the root of a checkout of the
    commit step 3 applies:

    ```sh
    JQ=$(mise which jq)
    STAMPS=${XDG_STATE_HOME:-$HOME/.local/state}/autodeploy-containers
    HC=$(mktemp -d)
    git clone -q --bare --filter=tree:0 https://github.com/Aetf/homelab-containers "$HC"
    sed -n 's/^ *versions:image-gateway-\([a-z-]*\): ghcr\.io\/\([^:@]*\):[^:@/]*@\(sha256:[0-9a-f]*\)$/\1 \2 \3/p' Pulumi.yaml |
    while read -r member repo digest; do
        token=$(curl -fsS "https://ghcr.io/token?scope=repository:$repo:pull" | "$JQ" -r .token)
        config=$(curl -fsS -H "Authorization: Bearer $token" \
            -H 'Accept: application/vnd.oci.image.manifest.v1+json' \
            "https://ghcr.io/v2/$repo/manifests/$digest" | "$JQ" -r .config.digest)
        revision=$(curl -fsSL -H "Authorization: Bearer $token" "https://ghcr.io/v2/$repo/blobs/$config" |
            "$JQ" -r '.config.Labels["org.opencontainers.image.revision"]')
        if [ ! -f "$STAMPS/$member.deployed" ]; then
            echo "$member $revision: no stamp"
            continue
        fi
        stamp=$(cat "$STAMPS/$member.deployed")
        git -C "$HC" merge-base --is-ancestor "$stamp" "$revision"
        case $? in 0) verdict=holds ;; 1) verdict=BEHIND ;; *) verdict=UNREAD ;; esac
        echo "$member $revision, stamp $stamp: $verdict"
    done
    rm -rf "$HC"
    ```

    The requests are anonymous: ghcr.io hands out a pull token for a
    public repository to anyone who asks. The source commit is the
    `org.opencontainers.image.revision` label of the image
    **configuration**, the blob the manifest's `config` names, which
    is what the third request fetches; `skopeo inspect` reports the
    same label under `Labels`. The manifest carries an annotation of
    the same name with another commit in it, the Alpine base image's,
    inherited from docker-alpine, and that is what `skopeo inspect
    --raw` or the second response shows. Read off the manifest, the
    comparison is between commits of two different repositories.

    It passes when every line ends in `holds` but zerotier's, which
    ends in `no stamp`: the reconciler deploys no zerotier tree, so
    nothing on the device is newer than that pin. `holds` is `git
    merge-base --is-ancestor` reading the stamp as the pin's revision
    or one of its ancestors, in a clone of homelab-containers. There
    is one line per `versions:image-gateway-*` key, and a key with no
    line is a pin the `sed` did not parse.

    The other two verdicts each have one answer:

    -   **`BEHIND`**: the device runs a commit the pinned build does
        not contain. The pins move before the window — Renovate's
        `renovate/major-gateway-rootfs` branch, approved from the
        Dependency Dashboard, or by hand to a newer build's tag and
        digest, every key to the same build — and then this reading
        and the pull probe above run again, the probe because it pulls
        the zerotier pin. homelab-containers publishes the whole estate
        from each push to its `main`, and the reconciler moves a stamp
        only to a pushed commit whose checks, that publish among them,
        have passed, so a build of the newest stamp's commit exists, and
        its revision descends from every stamp.
        A merge that changed nothing a machine is built from reads
        `BEHIND` too, since the reconciler moves that machine's stamp
        to the new commit all the same, and it gets the same answer.
    -   **`UNREAD`**: `git` could not find one of the two commits, and
        the message it printed above the line names which. An empty
        revision is a registry request that failed, and the `curl` error
        above it says which one; `null` is a configuration with no such
        label. A revision `git` cannot find is a commit GitHub does not
        serve for homelab-containers, above all a label read from
        somewhere other than the configuration.

    The stamps move until step 0 stops the reconciler, and a merge into
    the `main` of homelab-containers moves them only once its checks
    have passed and the reconciler's next run has reached it, minutes
    after the merge. A reading in between still reads `holds`. So this
    one is taken early enough that a `BEHIND` leaves time to move the
    pins, and step 0 takes it again once nothing can move a stamp.
-   **The host-side timers are stopped**: `check-gw.timer` and
    `autodeploy-containers.timer` — see step 0, which is inside the
    window only because it must not be forgotten.
-   **The window's time limit is 30 minutes** (operator ruling,
    `kluster-ops#603`), counted from step 1's first stop. From that moment the LAN has no resolver, so the limit is how
    long the household goes without DNS while a failure is read. When it
    passes with alice and bob not answering §5's first two readings, the
    window stops diagnosing and runs §6 (§4 step 4).
-   **No `pulumi` run of the bring-up overlaps the state backend's
    update window**: Tuesdays, 04:00 to 05:00 UTC (`REBOOT_DAY`,
    `REBOOT_TIME` and `REBOOT_WINDOW_MINUTES` in
    `lib/state_backend/settings.py`, rendered into the Butane file with
    no time zone, so Zincati reads them as UTC, its default). Zincati
    reboots the box into each new Fedora CoreOS release at the window
    after it is published, and Postgres goes down with it. Every run
    that reads or writes state holds the backend for its whole length:
    step 3, step 5, the ceremony's applies, and §8's `dns` first `up`.
    How an update in flight fares when the backend's server restarts
    is untested here, so the runs are scheduled around the
    window rather than through it: none starts that could still be
    running at 04:00 UTC on a Tuesday, and none starts inside the
    hour. In US Pacific time that is a
    Monday evening, 21:00 under daylight time and 20:00 outside it.
    Once CI holds its identities (§8.3), a merge starts a deploy chain
    that holds the backend too, so the same hour is one to merge
    nothing in.
-   **A current UniFi autobackup is in hand**: the newest copy under
    `~/.config/gw-backups/unifi/` (gateway.md §1.6). It is unrelated to
    the machines, and the cheapest insurance in the window.

## 4. The window

Downtime is the whole of steps 1 to 3, not the renames alone: the moves
are instant, but the push that follows pulls four root filesystems from
the registry over the site's uplink and unpacks each one, which is tens
of minutes rather than minutes. **Step 3 is also the first apply the
`physical` stack has ever had**, which is why it is run against the
gateway's resources, and what the overlay network's adoption depends
on, rather than as a plain `pulumi up`; what the form with no targets
would put inside this window, and what it costs to leave out, is
gateway.md §2.5.

The LAN has no resolver for that entire span — every lease names alice
and bob, and both are down. The device's own resolution is expected to
survive that, so the pulls proceed regardless — §3's reading of
`/etc/resolv.conf`, with `getent hosts` taken while both machines are
stopped, is what establishes it, and it is a precondition rather than a
remark because a device that resolves through the machines it hosts
fails every pull in this window.

**Step 0 — stop the host-side timers**, on the homelab host, as the user
that owns them:

```sh
systemctl --user disable --now check-gw.timer autodeploy-containers.timer
systemctl --user is-enabled check-gw.timer autodeploy-containers.timer  # disabled, twice
systemctl --user is-active check-gw.timer autodeploy-containers.timer   # inactive, twice
systemctl --user is-active autodeploy-containers.service                # inactive
```

Stopping a timer leaves a run it already started alone, and a deploy
the reconciler is in the middle of would land its stop and its renames
among step 1's and step 2's. So when the last line prints `activating`,
step 1 waits until the same line prints `inactive`; it can also print
`failed`, from a run that has ended, and only `activating` is waited
out. The run holds a lock
and ends on its own; killing it partway through its `ssh` to the device
is worse than the wait.

**Then §3's pin reading is taken again**, the same block from the same
checkout, once `systemctl --user is-active autodeploy-containers.service`
prints `inactive` or `failed`. With the timer and its last run both
stopped, nothing moves a stamp before step 3, so this is the reading
the window opens on; §3's can lapse at any merge into
homelab-containers before the timer stopped. It passes as §3's does.
A `BEHIND` or `UNREAD` calls the window off here, before step 1, by
the way back the next paragraph gives, and the pins move as §3 says
before another window.

A window called off after this step and before step 1 has changed
nothing on the device, and the way back from it is §6's last block
alone, which brings the timers back.

The daily check runs `gw-config/deploy.sh --check` and mails what it
finds with the instruction to run `deploy.sh`. The morning after the
window it would report the entire new layout as drift and tell its reader
to re-push the old boot chain and settings files over it, `--delete` and
all — and the house would lose DNS at the next boot either way. On a plain
reboot the machine links survive, and the restored settings bind
`/data/adguard-alice`, which no longer exists: a machine whose bind source
is missing is one nspawn refuses to start. On a post-firmware boot the
links are gone, and the restored `40-machines.sh` makes one to
`machines/<name>`, which is now a directory with no `/sbin/init`. Its
replacement, `check-gateway`, holds the device to the declared layout,
and starts at the end of §5. The weekly pull is not stopped: it reads
both layouts (gateway.md §1.6).

The reconciler's timer is the other writer of the machines' trees. Every five
minutes it runs the homelab-ops script `bin/autodeploy-containers`,
which fetches the `main` branch of homelab-containers and, for each of
`adguard-bob`, `caddy` and `adguard-alice` whose paths changed since
its last run, deploys that
target to the device with the repository's `just deploy` recipe. The
recipes assume the layout step 2 moves away from. The proxy's
validates the new binary against the residue under `/data/caddy`, which
is still there until §7, then stops the machine, moves
`/data/custom/machines/caddy` — the declared machine's directory, its
state and the ACME account included — to `caddy.old`, and starts a
bare tree in its place. The declared settings bind a state directory
that is no longer where they name it, so the machine fails to start
and retries every five seconds, every LAN vhost is down, and with the
daily check off the reconciler's own failure mail is the only notice. A
merge that touches only `caddy/`
takes that path. The resolvers' recipe fails safe at its first copy,
because their old state directory has moved, and that failure stops
every target after it. So the reconciler stops with the old check, and
§7 retires it rather than bringing it back.

**Step 1 — stop the machines.** State directories are moved out from
under running containers otherwise:

```sh
for m in adguard-alice adguard-bob caddy; do
    systemctl disable --now "systemd-nspawn@$m.service"
    rm -f "/var/lib/machines/$m" "/etc/systemd/nspawn/$m.nspawn"
done
```

The unit is systemd's own template and the declaration instances the
same one, so nothing here contends with anything: what the stop buys is
a quiet filesystem, and the two removals are hygiene —
`40-machines.sh` would relink the one and `30-nspawn-units.sh` would
overwrite the other, and neither should be describing a machine while
the move is in flight.

**Step 2 — move the old layout aside and put the state where the
declaration reads it:**

```sh
mv /data/custom/machines /data/custom/machines-old
for m in adguard-alice adguard-bob caddy; do
    mkdir -p "/data/custom/machines/$m"
done
mv /data/adguard-alice /data/custom/machines/adguard-alice/state
mv /data/adguard-bob   /data/custom/machines/adguard-bob/state
mv /data/caddy/data    /data/custom/machines/caddy/state
```

One rename takes the old trees and their `.old` copies together. The
overlay member gets no directory here: `40-machines.sh` creates the
state directory, and an empty one is what mints a new identity.

**Before step 3, read the pair `iot-pool-order` lands on,** from the
operator's workstation, with §3's helpers:

```sh
site_pair   # at most the rows of `iot-pool-order`, then the `predefined from` line
```

Step 3 runs only when nothing is above that line but the rows of
`iot-pool-order`, which a window retried after §6 finds there. A census
pair holds no custom policy but the census's (gateway.md §4.2), so the
order would refuse any other by name, partway through the apply. One
found here was made in the console after §3's probe, and it becomes a
census row or is deleted in the console before step 3 runs.

**Step 3 — apply the gateway's resources, and adopt the overlay
network,** from the operator's workstation, over the LAN:

```sh
mise x uv -- uv run ci-stack physical up \
    -t 'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway::kluster' \
    -t 'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$**::**' \
    -t 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay::kluster' \
    -t 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/identity:Identity::*'
```

It delivers the boot chain, the unit sources, the executables, the
authorized key, and for each machine its
settings file, its root filesystem, its mounted configuration and
secrets, its initial state where it has one, and the digest marker
naming the pin its tree came from. Installing the initial states is a
no-op for the machines that moved, whose state directories hold
state. The overlay member's is the one empty state directory, so it is
given its network file: the daemon asks to join the overlay at its
first start, and is admitted once the ceremony's step 2 creates its
member (gateway.md §1, §2.5).
Post-apply hooks converge and start the machines — writing
each machine's content stamp as they do — the overlay member last and
for the first time (gateway.md §1.1).

The targets are §3's preview's, and the last two are the adoption's:
the run reads the overlay network off Central into state, records the
`Overlay` component, and mints the CI identities on the workstation,
none of which writes to Central. From here on the identities are in
`physical`'s state, and they are live nowhere: an identity is live
where a daemon holds its secret, and the secret reaches CI only at
§8.3's sync, which runs after the ceremony's step 4 (gateway.md §2.6).

**The targets are what keeps the rest of the stack's first apply out
of this window.** Why that is safe, what the run without them adds and
what targeting does not remove are one argument, and it sits with the
ceremony it belongs to: gateway.md §2.5. What this step needs from it
is that a red `pulumi up` says the update failed rather than which
half of it converged, and that everything outside the gateway and
the adoption is applied at step 5 instead, with the LAN's DNS back up.

**Step 4 — read the failure, if there is one.** Every file's hook asks
systemd whether its machine reached active and fails the resource when it
did not, so a bad push is red rather than silent. What it does **not** do
in this window is put anything back: the swap it reaches for needs the
tree the push displaced, and on a first push there is none — the old tree
went to `machines-old` in step 2, and `machine-rollback` says so and
exits non-zero. A machine that fails to start therefore retries every
five seconds instead of settling in `failed`, and §6 by hand is the only
way back.

**The reading has the time limit §3 wrote down**, counted from step 1:
30 minutes. Once it has
passed with alice and bob not answering §5's first two readings, the
window stops diagnosing, takes down whatever it learned, and runs §6.
A step 3 still running at the limit is let return first rather than
interrupted, because a cancelled `up` can leave its operations pending
in state, which §6's state edit would then have to work around.

## 5. Verification

Run on the device unless noted:

```sh
dig @10.0.5.3 cloudflare.com +short          # alice answers
dig @10.0.5.4 cloudflare.com +short          # bob answers
machinectl list                              # four machines, all running
ls /var/lib/machines                         # four links, and nothing stale
ls /etc/systemd/nspawn                       # four settings files, nothing else
ls /data/on_boot.d    # the rendered scripts, 05-networkd.sh to 40-machines.sh, and 50-authorized-keys.sh until §7
leader=$(machinectl show --property=Leader --value zerotier)
nsenter --target "$leader" --mount -- /usr/sbin/zerotier-cli info
nsenter --target "$leader" --mount -- /usr/sbin/zerotier-cli listnetworks   # the overlay's network, ACCESS_DENIED
```

The client runs in the overlay member's mount namespace, entered through
the machine's leader, because `machinectl shell` cannot start a command in
a machine whose first process is s6-overlay rather than systemd
(gateway.md §1.6).

From the operator's workstation, `site_pair` (§3) reads the policies
of the `iot-pool-order` row, in the row's order, and nothing else above
the `predefined from` line.

The overlay member lists the network `conventions.overlay.NETWORK_ID`
names: as `ACCESS_DENIED` until the ceremony's step 2 creates its
member, or as `REQUESTING_CONFIGURATION` while Central has not answered
yet. A list without that network is a daemon that never asked to join,
which step 2's member cannot admit, so it is chased before the
ceremony's step 2 records the node id `info` printed (gateway.md
§2.5). The push log's
`machines: initial state for zerotier` line, and `networks.d/` under
`/data/custom/machines/zerotier/state`, say whether the network file
was placed before the daemon's first start.

`systemctl status udm-boot` says nothing about this push and is not on
the list: the hooks run the boot-chain scripts directly, and `20-units.sh`
never restarts the unit that runs it, so what that status reports is the
previous boot's run of whatever chain was on the device then.

The device carries one piece of older residue — a dangling
`/var/lib/machines/adguard.pre-rename` link and the failed
`systemd-nspawn@adguard.pre-rename.service` beside it. The first push
clears the link: `40-machines.sh` retires every link into the machines
root whose machine has no settings file behind it. The failed unit is a runtime
object with no file behind it and goes at the next boot, or to
`systemctl reset-failed`.

-   **The offline package cache takes in §3's install of the package
    set and gives up every deb no part of the set reaches.** The
    cache the old script left in `/data/custom/dpkg` was copied from apt's
    shared archives on some earlier boot. So it can hold debs that belong
    to no part of the set — an `frr` deb above all, which an offline
    post-update boot would install — and it lacks what §3's install
    fetched, which is still in the shared archives. It can also hold a
    package of that install at the version from before it upgraded it.
    Until a firmware update's boot records the firmware base, the new
    `10-packages.sh` keeps every package of the old cache its own download
    does not carry and never reads the shared archives (gateway.md §1.2),
    so none of that is repaired by anything else. Repair it by hand, once,
    now:

        set='systemd-container libnss-mymachines skopeo umoci rsync'
        took=$(awk -v RS= -v set="$set" '
            { n = split($0, l, "\n"); c = ""
              for (i = 1; i <= n; i++)
                  if (l[i] ~ /^Commandline: apt(-get)? / && (l[i] " ") ~ / install /) c = l[i] " "
              m = split(set, w, " ")
              for (i = 1; i <= m; i++) if (c != "" && index(c, " " w[i] " ")) { print; print ""; next } }
            ' /var/log/apt/history.log 2>/dev/null |
            awk '/^(Install|Upgrade): / {
                sub(/^[A-Za-z]+: /, ""); n = split($0, e, /\), /)
                for (i = 1; i <= n; i++) {
                    sub(/\)$/, "", e[i]); sub(/, automatic$/, "", e[i]); split(e[i], f, / \(/)
                    sub(/:.*/, "", f[1]); sub(/.*, /, "", f[2]); print f[1], f[2]
                } }')
        [ -n "$took" ] || echo "history.log holds no apt install of any of $set: nothing copied in"
        printf '%s\n' "$took" | while read -r pkg version; do
            [ -n "$pkg" ] || continue
            [ "$(dpkg-query -W -f '${Version}' "$pkg" 2>/dev/null)" = "$version" ] || continue
            for deb in /var/cache/apt/archives/"$pkg"_*.deb; do
                [ -f "$deb" ] && [ "$(dpkg-deb -f "$deb" Version)" = "$version" ] || continue
                for old in /data/custom/dpkg/"$pkg"_*.deb; do
                    [ -f "$old" ] && [ "${old##*/}" != "${deb##*/}" ] && rm -v "$old"
                done
                [ -f /data/custom/dpkg/"${deb##*/}" ] || cp -v "$deb" /data/custom/dpkg/
            done
        done
        if deps=$(apt-cache depends --recurse --no-suggests --no-conflicts \
                --no-breaks --no-replaces --no-enhances $set); then
            closure=$(printf '%s\n' "$deps" | grep -v '^ ')
            for deb in /data/custom/dpkg/*.deb; do
                name=${deb##*/}
                printf '%s\n' "$closure" | grep -qxF "${name%%_*}" || rm -v "$deb"
            done
        else
            echo "apt-cache depends failed: nothing removed"
        fi

    **What is copied in is what the installs of the set installed**, as
    apt recorded them in `/var/log/apt/history.log`: the `Install:` and
    `Upgrade:` lines of every entry whose `Commandline:` runs `apt` or
    `apt-get` with the word `install` anywhere on it and names at least one
    package of the set. §3's install matches whatever its options and
    their place (`apt-get -y install …`), and so does the set installed a
    few packages at a time. Each package is copied in at the version its
    entry installed, and only while that is still the version installed, so
    a version a later entry superseded is skipped. Any other version of
    that package in the cache is removed, so the cache does not keep an old
    deb of the set beside dependencies at the new version. A firmware
    package that some other apt run upgraded is not in those entries, so it
    is not copied in; one an install of the set upgraded on the way is, and
    so is anything else a command that named the set installed, which the
    removal below drops unless the set reaches it. **The removal** takes every deb whose package
    `apt-cache depends --recurse` does not reach from the set through what
    apt installs by default, recommendations included. That reaches far
    into the firmware, so it removes only what no part of the set needs,
    FRR's debs among them. It reads apt's lists, which §3's install
    fetched; after a firmware update since then, run `apt-get update`
    first. A closure `apt-cache` failed to read is no closure, since its
    empty answer would reach nothing and so remove every deb: the step
    says so and removes nothing.

    The copy-in needs the log entries and the debs. apt writes an entry
    only for a run that changed something, so re-running §3's install once
    the set is in place adds none, and the entries that count are those of
    the runs that installed it. When the log no longer holds any of them (it
    was rotated), the step says so and only removes.
    When the debs are gone from the shared archives (an `apt-get clean`
    or a firmware update since §3), nothing is copied. Either way the cache
    lacks what §3's install fetched until the next online post-update
    boot, and an offline post-update boot before then fails and says so.

    Until the next firmware update's boot, the cache is a superset: it
    never shrinks, and it holds whatever of the set's closure this step
    left in it. **What confirms the new mechanism is the script's own
    line** on the first boot that installs anything. On a boot that finds
    part of the set, such as a push that grows it, the line is
    `packages: no firmware base in /data/custom/dpkg.base/status yet:
    downloading …`. On the first boot after a firmware update, it is
    `packages: none of … is installed on a firmware release the saved base
    is not from … recording it as the base`, then `packages: downloading
    what the firmware base … lacks`. From that update on, the cache is
    exactly what the firmware lacks for the set.

    **The repair passes when `/data/on_boot.d/10-packages.sh --check`
    prints nothing.** Before a base exists, that says every member of the
    set has a deb in the cache, not that the superset holds every
    dependency (gateway.md §1.2). `gateway-health` takes the same reading
    every day from the end of this section.
-   **The resolvers kept their configuration**: each interface shows the
    filters, clients and rewrites it had before the window. A resolver
    that came up on factory settings means its state did not move.
-   **The proxy serves, and its issuance succeeded.** From a LAN host,
    against the address rather than the name, because the site block ends
    in `handle { abort }` and an unmatched name gets no answer at all:

    ```sh
    curl --noproxy '*' -sS --resolve unifi.unlimited-code.works:443:10.0.5.180 \
        https://unifi.unlimited-code.works/ -o /dev/null -w '%{http_code}\n'
    ```

    `--noproxy '*'` is what makes the pin hold: where the shell's
    environment names an HTTP proxy, `curl` sends it a `CONNECT` for the
    name and never uses the address `--resolve` gives, so the status
    printed would come from wherever that HTTP proxy's own resolver sends
    the name.

    Repeat for each declared vhost and for each legacy vhost the census
    carries. A **new certificate is expected** — the state carried across
    holds the account, not a certificate for these names — so what is
    checked is that issuance finished: the request above serves on a
    certificate for the declared zone, and
    `journalctl -u systemd-nspawn@caddy.service` shows the obtain
    completing rather than retrying.

    **A stalled DNS-01 challenge is the failure to expect here.**
    Neither site block names a resolver, so the propagation check asks
    the challenged zone's own name servers (gateway.md §1), and this
    window is the first time that path runs on this device. The log at
    debug level is what shows it: before each check the proxy writes
    `checking authoritative nameservers` naming the servers it is about
    to ask — which should be the zone's own name servers, never this
    device's resolver — and `certificate obtained successfully` when the
    order completes. What a stall looks like is a propagation timeout
    followed by the proxy's own retries, which are slow and unattended:
    read the log, and do not intervene between them.
-   **A second apply reports no changes and restarts nothing**, which
    is the stamp mechanism proving itself on the path every later apply
    takes. Inside the window that is step 3's command run again,
    targets and all. The same command without them has plenty to
    report here however well the push went — the whole cloud half is
    still uncreated — so the no-change reading over the whole stack is
    unavailable rather than failed, and it is step 5's pass condition
    below.
-   **The stack's exports are readable and worthless, which is worse
    than absent.** An output whose value depends on a resource that
    does not exist yet is written to state as Pulumi's unknown
    sentinel, the literal string
    `04da6b54-80e4-46f7-96ec-b56ff0331ba9`, which
    `pulumi stack output` returns as an ordinary value. A
    `StackReference` reader gets no such string: a preview reads every
    output of the stack as unknown, and an update reads the poisoned
    ones as absent or `None` (framework/pulumi.md §1.4). A targeted
    apply against a stack that has state leaves the outputs of a
    resource outside the target set as state holds them; this one has
    no state, so **every export whose value comes from a resource
    outside the targets is of that kind** — the kubeconfig and the
    talosconfig among them. The CI identities' exports are real from
    step 3, which creates the identities, and they wait all the same,
    for §8.3. Nothing may read an export between step 3 and step 5:
    `credentials derived sync` and each `StackReference` reader wait,
    and nothing in this section reads an export at all.
-   **The routing suite holds this program's configuration.** The site
    holds it (`physical`'s preview reads it, and plans nothing), and the
    suite runs it as the controller's children:

    ```sh
    pgrep -a bgpd                                       # one bgpd
    ps -o comm= -p "$(ps -o ppid= -p "$(pgrep -x bgpd)")"  # ubios-udapi-ser
    cat /proc/"$(pgrep -x bgpd)"/cgroup                 # 0::/bgpd
    # both address families, both prefix-lists, the cap in each family,
    # and the IPv6 route-map with the line that applies it:
    vtysh -c 'show running-config'
    # "Idle" until the worker peers, "Established" after:
    vtysh -c 'show bgp neighbors 192.168.70.10 json' | jq '.[].bgpState'
    /data/custom/bin/gateway-health                     # silent
    ```

    `gateway-health` is the reading that proves the configuration
    *accepted*: the daemon answers for the declared peer at the
    cluster's AS (gateway.md §1.6). **Before the worker VM exists the
    peer state is `Idle`** — the daemon holding the configuration with
    nobody to peer with. Once the worker peers it is `Established`,
    `ip route show proto bgp` lists the pool's IPv4 host routes, and
    `ip -6 route show proto bgp` its IPv6 ones, each `via` the worker's
    link-local on the cluster VLAN's bridge
    (`conventions.HOMELAB_NODE_LINK_LOCAL`). A route through a
    link-local is installed with nothing yet answering there, so the
    IPv6 reading goes one step further: `ping -6 -c1
    <link-local>%<bridge>` answers, and `ip -6 neigh show <link-local>`
    then names the MAC the worker is declared with
    (`conventions.HOMELAB_NODE_MAC`).
-   **The daily check starts, last**, on the homelab host as the user
    that owns it, once every reading above has been taken. It holds the
    device to the cache repair's pass and to the issuance, among the
    rest, so it runs after both:

    ```sh
    systemctl --user start check-gateway.service
    journalctl --user -u check-gateway.service -n 20 --no-pager   # the healthy line, then "checked in: check-gateway"; no finding
    systemctl --user enable --now check-gateway.timer
    ```

    A finding here is read through the playbook it names (gateway.md
    §3) before the timer is enabled. `udm-boot.service` is the one
    reading this run cannot take about the push: its state is the
    previous boot's run of the old chain, as above, which the old check
    reported clean. From the timer on, the device is read every day
    again, starting on the day of the window.

**Step 5 — apply the rest of the stack**, from the operator's
workstation, once every reading above has been taken and every check
with a pass condition has passed, and the resolvers are answering
again. Outside the window, and no longer against a clock. It is two
runs: the first leaves the overlay's network and members out, and the
second, with no targets, converges them (gateway.md §2.5).

**First, everything but the overlay's network and members**, run until
it passes:

```sh
mise x uv -- uv run ci-stack physical up \
    --exclude 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/network:Network::kluster-network' \
    --exclude-dependents
```

It completes the ceremony's step 1 (gateway.md §2.5) — the cloud
fleet, the Talos bootstrap, the worker VM, the backup bucket — and
re-walks the gateway as a no-op against the stamps, the orders aside.
Every member takes the network's id from the network, so
`--exclude-dependents` leaves each of them out with it, and nothing
reaches Central (`tests/test_targeted_import_engine.py`). A stack holding the bridged
`FirewallZonePolicyOrder`s plans one create and one delete per pair, the
type being part of the URN: the create reads the pair and refuses a
policy the census does not own, and the delete sends nothing. **That run
replaces and drops no census policy**: a create has no old list to carry
one from, so an original still on the pair reads as foreign and the run
is refused. A census edit waits for the run after it. A cloud resource
that fails here fails with the LAN's DNS up and time to spend on it: it
is retried rather than worked around, and nothing about it is a reason
to touch the device. **It passes when the same command, run again,
reports no changes.** Until it has passed, step 2 of the ceremony is the
only later one that can run — step 3 reads an address off a machine
this run boots.

**A fleet that booted without the balancer in apid's certificate**
fails that first run at its first Talos apply. The resource retries
for ten minutes and fails with an x509 error naming the balancer's
address: `certificate is valid for <private IPv4>, 127.0.0.1, <IPv6>,
not <the balancer's IPv4>`. Every Talos call is dialed at the
balancer, and a node verifies only with the SANs its booted
configuration carries (declarative/physical.md §2). The program
renders the address into every control plane's configuration, but
`metadata.user_data` is under `ignore_changes`, so no run reaches the
configuration a running instance booted with. Nor can it be repaired
by hand: the talosconfig is an export the first run writes only when
it completes, and no other client credential exists outside the
state. What is left is the property that one node carrying the SAN is
enough to reach every node, by its private address. This recovery is
for a cluster that has not been bootstrapped, which is the only state
that fault leaves behind, since nothing past the first apply is
created. It is two runs: the first gives `cp3` a new instance, which
boots the current rendering and so carries the SAN, and the second
bootstraps through it. The replacement is delete-first, as every
deliberate replacement of a control plane is (operations.md §3.1):
the old instance is terminated before the new one launches, so two
instances of the name `cp3` never run at once. Between two instances
that both booted a rendering stating the name, the name is shared.
Before the bootstrap neither holds etcd data, so each would join with
an empty data directory and remove the other's member, and
bootstrapping while both exist would leave two nodes named `cp3`
removing each other. On a bootstrapped cluster the removal runs one
way, the joining node removing its data-holding predecessor
(declarative/physical.md §1). The A1 quotas hold exactly the fleet
(`components/cloud/guardrails.py`), so a launch beside the old
instance would be refused in any case. **No etcd step comes before
the termination**, as one does on a bootstrapped cluster
(operations.md §3.1): with no data in etcd there is no leadership to
forfeit, no snapshot worth taking, and no Node object to delete.

**The operator gives a go before each run**, and each `up` is
confirmed only after its own preview has been read. **The gateway stop
holds for both**: the preview shows no operation on anything under
`kluster:gateway:Gateway` and none of a `unifi:` type, and if it shows
one, the run is not confirmed and the preview is reported.

*Run 1 terminates `cp3`'s instance and creates it again, and writes
nothing else.* `cp3` because `cp1` holds the dedicated VIP and the
attached volume and is the node the bootstrap names, and between `cp2`
and `cp3` the declaration makes no difference. The capacity reading of
operations.md §3.4, for `cp3`'s AD at the declared size, passes in the
hour before the termination. A launch the AD refuses after it leaves
`cp3` missing until a retry finds capacity, which before the bootstrap
costs calendar time and nothing else.

It is operations.md §3.1's lost-node block, from its `read` on, with
its `up` targeted: the instance, and every resource in the state that
names it. Those are the instance's balancer backends, one per port the
balancer forwards on each family, and nothing else, since `cp3`
carries no volume (`conventions.NODE_VOLUMES`). Talos day 1 names the
instance too, and is in no state yet, so a run that does not target it
leaves it uncreated. Targeted, the run writes nothing it does not
name, so the gateway, the overlay and Talos are out of it by
construction rather than by an exclusion. An exclusion is not the
form: with `--exclude-dependents`, the engine forbids every delete in
the run, the backends' replaced originals included, and those then
stay in the state as pending deletes that no later preview shows.

```sh
ocid() { mise x uv -- uv run ci-stack physical stack export | mise x -- jq -r --arg t "$1" --arg n "$2" '.deployment.resources[] | select(.type == $t and .outputs.displayName == $n) | .id'; }
urns() { mise x uv -- uv run ci-stack physical stack --show-urns | sed -n 's|.*URN: \(urn:.*\)$|\1|p' | grep -E "$1"; }
S=$(urns '\$oci:NetworkLoadBalancer/backendSet:BackendSet::' | wc -l); echo "$S"    # the number of backend sets
T=($(urns '::kluster:cloud:CloudNodes\$oci:(Core/instance:Instance::kluster-cp3|NetworkLoadBalancer/backend:Backend::kluster-nlb-.*-cp3)$'))
printf '%s\n' "${T[@]}"          # the instance, and its backend in each backend set
I=($(ocid oci:Core/instance:Instance kluster-cp3)); printf '%s\n' "${I[@]}"    # one identifier
mkdir -p .claude; printf '%s\n' "${T[@]}" > .claude/cp3.urns

[ "$S" -gt 0 ] && [ ${#T[@]} -eq $((1 + S)) ] && [ ${#I[@]} -eq 1 ] && credentials derived oci-physical terminate "${I[@]}"
credentials derived oci-physical read "${I[@]}"
[ "$S" -gt 0 ] && [ ${#T[@]} -eq $((1 + S)) ] && mise x uv -- uv run ci-stack physical refresh --run-program "${T[@]/#/--target=}"
[ "$S" -gt 0 ] && [ ${#T[@]} -eq $((1 + S)) ] && mise x uv -- uv run ci-stack physical up "${T[@]/#/--target=}"
```

`ocid` and `urns` are the helpers of operations.md §3.1. The
termination, the refresh and the `up` each run only at the count the
step knows, as there, and the termination waits until both lists hold
theirs. `terminate` deletes the
instance with its boot volume and prints both once they read
`TERMINATED`, and `read` prints `TERMINATED` again. The refresh drops
the instance, which reads back without an ID, protected as it is
(declarative/physical.md §1), and keeps the backends, which OCI keeps
for a terminated instance. The `up` creates the instance from the
program, protected, and moves each backend to it. `T` holds what the
state named before the refresh, which takes the instance out of the
state, so the `T` line run again after the refresh would miss it: the
list is written to `.claude/cp3.urns` before the termination, a retry
reads it back with `T=($(cat .claude/cp3.urns))` and runs `S` and the
gated `up` again, and the file is deleted once run 1 has passed.

The preview reads one create, of `kluster-cp3`'s instance, a
replacement or an update of each balancer backend named for `cp3`, and
nothing else: no `talos:` resource, nothing under
`kluster:gateway:Gateway`, and no other instance. The cluster's
secrets (`talos:machine/secrets:Secrets`) are unchanged. **Stop,
before the termination**, if `S`, `T` or `I` does not print what its
comment says, or if a backend named for `cp3` in
`ci-stack physical stack --show-urns` is missing from `T`. **Stop, before
confirming the `up`**, on the gateway stop, any operation on a `talos:`
resource, or a replacement or a delete of anything but the backends
named for `cp3`. A launch refused for capacity, or refused on the A1
quota while OCI still counts the terminated instance (operations.md
§3.1), leaves `cp3` missing and the other two nodes as they were: it
is reported, and the retry above, on a fresh go, is the next run. Any
other failure is reported, not retried.

**Run 2 waits until the state holds no pending delete**, which this
read, of the URNs alone, shows:

```sh
s=$(mise x uv -- uv run ci-stack physical stack export) && mise x -- jq -r '[.deployment.resources[] | select(.delete) | .urn] | length, .[]' <<<"$s"   # 0
```

It prints the count of pending deletes and then their URNs. A URN it
prints is a resource the engine created a replacement for and has not
yet deleted; it is reported, and run 2 waits. A read that prints no
count is no reading, since `jq` reads only what the export returned,
and run 2 waits on it too.

Between the runs a reading may be taken, from any host with an IPv4
route. It gates nothing. The balancer's address is read off the
resource's own state, since no export may be read before step 5 has
passed:

```sh
NLB=$(mise x uv -- uv run ci-stack physical stack export | mise x -- jq -r '.deployment.resources[]
    | select(.urn | endswith("::kluster-nlb"))
    | .outputs.ipAddresses[] | select(.isPublic) | .ipAddress')
for i in 1 2 3 4 5 6 7 8; do
    openssl s_client -connect "$NLB:50000" </dev/null 2>/dev/null \
        | openssl x509 -noout -ext subjectAltName
done
```

The answers that list the balancer's address among their SANs are the
new `cp3`'s. The field names in the `jq` filter follow the bridged
SDK's convention and have not been read off a live state; an empty
`$NLB` means the reading was not taken, not that it failed.

*Run 2 is step 5's first form*, with the gateway excluded as well and
nothing else changed. The exclusion leaves the controller and the
device unwritten whatever the checkout declares for them, and nothing
in the cloud or Talos sections reads a gateway output:

```sh
GW='urn:pulumi:physical::kluster-py::kluster:gateway:Gateway**'
mise x uv -- uv run ci-stack physical up \
    --exclude 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/network:Network::kluster-network' \
    --exclude "$GW" \
    --exclude-dependents
```

The preview reads creates for the Talos day-1 resources and for
whatever else of the first form the failed run left uncreated, and no
replacement or delete of a cloud resource. **Stop, before confirming**,
on the gateway stop, or on any replacement or delete of an instance, a
backend, the dedicated VIP or a volume. The applies to `cp1` and `cp2`
name them by their private addresses. A connection the balancer hands
to either of them fails verification and is retried on a new one,
which the balancer may hand to `cp3`, whose apid forwards the call to
the node it names. The balancer hashes each connection on its five
fields and the provider opens a new connection on each attempt, so
each apply lands within its ten minutes of retries, and each node it
lands on carries the SAN from then on.

**One warning is expected in this run**, on the applies, and in its
preview too: `Cannot check reboot requirement … Using 'auto' mode (may
reboot)`. The apply mode, `staged_if_needing_reboot`, is decided by a
single dry run the provider makes outside its retries, and that one
connection is likely to land on a node without the SAN and fail
verification. The apply is then made in `auto` mode and may reboot the
node. Before the bootstrap that costs only time: the next apply and the
bootstrap retry through the reboot. The warning is not reported and
does not stop the run.

After confirming, a Talos
resource that times out with the x509 error naming the balancer's
address is reported with its full message, and the next run is the
same command on a fresh go. Any other failure is reported, not
retried. A health gate that fails on etcd after a bootstrap that came
late is reported too, and its reading and when the same command runs
again are declarative/physical.md §6. The run passes by step 5's own condition: the same command,
run again, reports no changes.

**Last, the run with no targets**, once step 5's first run and the
ceremony's step 2 have passed: it writes the default route, the tunnel,
whose next hop step 2 creates and reads answering, and the flow rules
that confine the CI identities to that address. The order protects a
device that opts in and the CI identities, not the home: no route it
writes names a home prefix, and no member that has not opted in
installs anything new (gateway.md §2.2). Each personal device's setting is read
before it — `zerotier-cli get <network id> allowDefault` and
`allowDNS` on a desktop, Route Via ZeroTier and the DNS mode on a phone
— because a device left opted in takes the route and the block the
moment Central holds them. So is the homelab host's, as root on the
host, `zerotier-cli get 83048a0632b6ba9b allowDefault`, which prints
`0`: its whitelist refuses the route either way (homelab-host.md §4),
and the read moves the finding the route-table reading after the `up`
would make ahead of the write.

```sh
mise x uv -- uv run ci-stack physical preview
mise x uv -- uv run ci-stack physical up
```

The preview is read as gateway.md §2.5 step 3 reads it: the network
row, a `+` for every roster entry but the gateway's, and no row for
`zerotier:index:Member kluster-member-udm`. Any row there, `+`, `~` or
`+-`, and the run is not made: a `+` means step 2 has not been made
against this state, and the others write to the gateway's admission
beside the flow rules that confine the CI identities to its address.
The pinned bridged provider plans no row there, as read live on
2026-11-15, and gateway.md §2.5 step 3 says why the stop rule stands
all the same. After the `up`:

-   On the homelab host and on the operator's workstation,
    `r=$(ip -4 route show) && grep -cF 'via 10.144.1.1' <<<"$r"`
    prints `0`: a member that has not opted in installs the subnet route
    alone. A read that prints no count is no reading.
-   From a LAN client, Home Assistant answers through the reverse proxy,
    and so does a service of the legacy cluster.

**Stop, and the way back:** a route via `10.144.1.1` on a member that
has not opted in. The default route is deleted at Central by hand, from
an uplink that still resolves, by setting the network's route table
back to the one route Central held before this run. The request goes
from the root of the checkout that holds `.credentials/`, and the token
reaches `curl` on its standard input rather than on its command line:

```sh
{ printf 'Authorization: token '; mise x uv -- uv run ci-stack physical config get zerotierApiToken; } |
    curl -sS -X POST -H @- -H 'Content-Type: application/json' \
        -d '{"config":{"routes":[{"target":"10.144.0.0/16"}]}}' \
        https://api.zerotier.com/api/v1/network/83048a0632b6ba9b |
    mise x -- jq -c .config.routes                     # [{"target":"10.144.0.0/16","via":null}]
```

Each member drops the route at its next configuration refresh.
**Until the cause is fixed, every `physical` run is made in step 5's
first form**, `--exclude` on the network with `--exclude-dependents`,
the ceremony's remaining applies included, because a run with no
targets writes the route back. The next `ci-stack physical preview` shows it
as the diff of record.

**It passes when a further `ci-stack physical up` reports no changes**, which is
the whole-stack form of §5's second-apply reading and the one the soak's
previews go on repeating. **One diff may appear there
without anything having drifted**: `routes` on
`zerotier:index:Network kluster-network`, where the only
difference is `via` on the `10.144.0.0/16` route — declared absent,
read back as `""`. None is expected, since the provider hashes the two
alike; one that appears is that normalization rather than anything
Central did, and the remedy is in this program, not at Central: the
overlay component declares `via=''` for the route the census gives no
`via` (`components/overlay/`), and the reading is taken again once
that lands. A `routes` diff that differs in anything else — a target,
or a `via` naming an address — is not this, and is read as gateway.md
§2.5 step 3 reads the first one.

**Home Assistant's address mode is set in the sitting of the run that
changes its allow.** Whichever `physical` run's preview shows the IPv6
policy of Home Assistant's allow taking the derived address (gateway.md
§4.2 rule 1) is the run that rule's `ha network update` is made beside,
and that run passes only once the rule's reading does. Where that run is
one of this step's, its preview is also where the policy is read as an
update in place: a replace there is a census policy the run would
replace, against step 5's first-run rule above (that run replaces and
drops no census policy), so the edit waits for the run after it, and
the sitting goes with the edit.

**Nothing in §4 or §5 is irreversible**, step 5 included: what it
creates is outside everything §6 undoes, and having it in place
neither closes the rollback nor changes it. §8's `dns` first `up` has
a way back of its own that costs what §8.2 says, and leaves this
section's rollback as it was. The point of no return for the device is
§7:
the cleanup deletes the old trees, and the removal commit takes the
scripts that converge the old layout out of yadm. Neither happens before
the soak, which runs until the rest of the ceremony has (gateway.md §2.5
steps 2–4) and a `physical` preview over the overlay comes back clean.

## 6. Rollback

Available while `machines-old` was on the device and yadm still held
the retiring scripts. The device no longer has this rollback (§7), and
what follows is the procedure as the soak held it. A machine's own
rollback, `machine-rollback` (gateway.md §1.1), is unaffected. On the
device:

```sh
for m in adguard-alice adguard-bob caddy zerotier; do
    systemctl disable --now "systemd-nspawn@$m.service"
    rm -f "/var/lib/machines/$m"
done
mv /data/custom/machines/adguard-alice/state /data/adguard-alice
mv /data/custom/machines/adguard-bob/state   /data/adguard-bob
mv /data/custom/machines/caddy/state         /data/caddy/data
mv /data/custom/machines /data/custom/machines-new
mv /data/custom/machines-old /data/custom/machines
```

The four units are the same template instances the old layout used, so
all four are named here. The new machine directory has to be moved aside
before the old one comes back, or the old trees land *inside* it. The
links have to go rather than be left: they point at
`machines/<name>/rootfs`, which stops existing at the rename, and the old
`40-machines.sh` does not repair one. Its test follows the link, sees
nothing at the far end and therefore tries to create it — and `ln -s`
refuses, because the link file itself is there. Every start would fail
against a root filesystem that resolves to nothing.

Then, from the workstation:

```sh
~/.config/gw-config/deploy.sh
ssh gw 'for m in adguard-alice adguard-bob caddy; do
            systemctl enable --now "systemd-nspawn@$m.service"; done'
dig @10.0.5.3 cloudflare.com +short
```

The push restores `on_boot.d/`, `/etc/systemd/nspawn/` and the unit
sources — it mirrors both directories with `--delete`, which is what
takes the new boot chain back off the device — and it starts nothing, so
the machines are enabled by hand.

**And the deployment's own half.** A rollback after step 3 leaves state
recording every gateway resource as applied, so the next `pulumi up`
pushes the new layout straight back into the restored tree. The
device-side children have to leave state before that can happen — each
named individually, each with its own dependents:

```sh
mise x uv -- uv run ci-stack physical stack --show-urns | grep 'URN:' | grep -F '::kluster:gateway:Gateway$' | grep -E \
    '::kluster-(persistence|nspawn|caddy|adguard-alice|adguard-bob|zerotier|routing|access)$'
# then, for each URN that printed:
mise x uv -- uv run ci-stack physical state delete --target-dependents '<urn>'
```

The filter is anchored to the gateway's own children: it prints the
eight the pattern names and nothing else. A name alone is not
enough, because the overlay's provider,
`pulumi:providers:zerotier::kluster-zerotier`, ends the way the
gateway's ZeroTier machine does. A `state delete
--target-dependents` on that provider is refused on the protected
network, and the `--force` the refusal suggests would drop the
provider, the network and the identities from state with it.

**Not the gateway component itself.** Deleting the parent takes every
descendant with it, and one of them is `kluster-firewall`, whose
resources live on the *controller* — the cluster VLAN, its firewall zone,
the address groups and the zone policies. The device-side rollback does
not touch any of those, so they still exist; forgetting them from state
leaves the next apply trying to create a second VLAN 7 with duplicate
policies, or failing on the names. `kluster-firewall` stays in state
because nothing undid what it did.

**Nor the overlay's adoption.** Step 3 also left in state whatever of
the overlay's adoption it reached: the `Overlay` component, the CI
identities, the network and the overlay's provider, all four where it
got that far. None of them holds anything on the device, and none of
them wrote anything to Central, so the rollback has nothing of theirs
to undo. A retried window reuses each of them that is in state: its
step 3 plans it as unchanged, and mints no second identity for one it
holds.

**`pulumi destroy` is not a way back**, with or without a target. A unit
resource's delete disables the unit and removes the live copy, and
`udm-boot.service` is one of this program's units: destroying it leaves
the boot chain's own unit disabled, which the retiring push restores as a
file and never enables. The paths destroy would take are the ones the
rollback just put back — the boot-chain scripts and the unit sources —
so run after §6 it undoes the rollback rather than the push.

Nothing runs an apply unattended in the meantime — continuous integration
cannot reach the LAN (§3) — so the window between the device-side
rollback and the state edit is not a race.

**What the rollback leaves behind, and why it is inert.** The device is
serving again with all of it in place:

-   `authorized-keys.service`, enabled, with its executable under
    `bin/`, and `machine-rollback` beside it — the retiring push writes
    one file into `bin/` and takes nothing out of it. The keys one is
    append-only.
-   **The site's BGP configuration, and the routing suite it runs.**
    The rollback takes nothing off the controller, so the suite keeps
    running and dials the worker VM, which does not exist, and learns no
    route (§2). Going back to a site with no session is deleting the
    configuration on the console's BGP page, which stops the suite.
-   **One drop-in per machine**, at
    `/etc/systemd/system/systemd-nspawn@<name>.service.d/10-kluster.conf`
    — four of them, carrying `Restart=always` with its five-second
    delay and, for each machine on the container VLAN, the `After=`
    on the bridge's device unit (gateway.md §1). The retiring push
    mirrors `on_boot.d/` and the settings files and knows nothing
    about that directory, and the script that would otherwise remove
    a drop-in nothing declares is itself off the device by then — so
    these outlive the rollback, and the ones for the machines the old
    layout starts again go on amending the very template instances it
    starts them as. That is where "inert" needs its qualification: an
    old machine that starts is unaffected, and one that cannot start
    now retries every five seconds instead of settling in `failed`,
    which is loud in the journal rather than dangerous. The one for
    `zerotier` amends a unit nothing enables. Taking them off is part
    of the rollback rather than of the cleanup after it:

    ```sh
    for m in adguard-alice adguard-bob caddy zerotier; do
        rm -rf "/etc/systemd/system/systemd-nspawn@$m.service.d"
    done
    systemctl daemon-reload
    ```
-   `machines-new/`, which is where the overlay member's minted identity
    now lives, with the network file the daemon keeps beside it —
    `machines-new/zerotier/state`. **A retry of the window
    has to carry that directory across**, or the member mints a second
    identity and its node id is not the one the roster authorizes.

**Last, the host-side timers change back**, on the homelab host as the
user that owns them. `check-gateway` holds the device to the declared
layout, which the rollback has just taken away, and gw-config is the
device's tracker again, with the old layout the one the old check and
the reconciler were written against:

```sh
systemctl --user disable --now check-gateway.timer
systemctl --user enable --now check-gw.timer autodeploy-containers.timer
systemctl --user list-timers check-gw.timer autodeploy-containers.timer
```

The listing shows both timers, each with a next run. Without this step
nothing runs the daily drift check, and a homelab-containers merge
reaches the device only when someone deploys it by hand. The weekly
pull is in neither list: it reads both layouts and keeps running across
the rollback (gateway.md §1.6).

The daily check's check-in stops with its timer, so its Home Assistant
timer goes too: in Home Assistant, the action `timer.cancel` on
`timer.homelab_ops_check_gateway`. Left running, it expires 36 hours
after the last check-in and pushes "no check-in from
homelab-ops/check-gateway" about a check the rollback stopped on
purpose. A retry of the window starts it again with the check's first
run (§5).

## 7. Cleanup and retirement

Every absorbed resource ends with a removal commit in its old tracker
(cluster/migration.md rule 0.3). These land after the soak, each in its
own repository, and `kluster-ops#79` holds them, gw-config's pointer
commit among them.

**On the device**, delete what nothing declares: `/data/custom/machines-old`
(the old trees and their `.old` copies), `/data/adguard-*` if anything is
left of them, the rest of `/data/caddy`, `/data/custom/nspawn/`, and
`/data/on_boot.d/50-authorized-keys.sh`, whose work is now a unit and an
executable (gateway.md §1.4). **Done on 2026-11-22**, once the operator
had ruled the soak over (`kluster-ops#935`): `/data/adguard-*` were
already gone, and the rest was deleted. Deleting `machines-old` is
what ended §6. After the deletions all four machines were active and
both resolvers answered.

**The routing retirement below ran on 2026-11-14** (`kluster-ops#736`).

**A device that ran `frr-config.sh` has its `/etc/frr` put back by
hand, once, before the first apply that declares the site's BGP
configuration** (gateway.md §1.3). That apply's deletes take what
`frr-config.sh` was delivered as — its unit, its executable, its source
under `/data/custom/frr` — and nothing under `/etc`, so three things are left
that no resource owns: `/etc/frr/frr.conf`, which holds the session
password; `bgpd=yes` in `/etc/frr/daemons`; and the stamp
`/etc/frr/frr.conf.kluster-applied`. They come back from the image's
own copies, which are what every device of this model runs the suite
on, so no second configuration and no copy of the password stays in
`/etc`; the controller writes nothing there (gateway.md §1.3), and
`gateway-health` silent after the apply is the reading that the suite
runs on them. The restore comes before the apply so that the suite's
first start, at the apply's create, is on the image's own `/etc/frr`.
In a LAN session on the device, in the sitting of that apply:

```sh
cp -p /mnt/.rofs/etc/frr/frr.conf /mnt/.rofs/etc/frr/daemons /etc/frr/
rm -f /etc/frr/frr.conf.kluster-applied
systemctl reset-failed frr-config.service
cmp /mnt/.rofs/etc/frr/frr.conf /etc/frr/frr.conf    # silent
cmp /mnt/.rofs/etc/frr/daemons /etc/frr/daemons      # silent
```

Before the apply, on the device, record its policy rules, which the
apply must leave as they are, and read them as they are recorded:

```sh
ip -4 rule show | tee ~/rules.before
```

The kernel always holds policy rules, so a recording that shows none
failed and is taken again.

**The apply** is one targeted run from the operator's workstation: the create of the configuration, the
update of the health executable, the four resources the retirement
deletes, and every resource whose dependencies in the state name one
of those four. A resource the program no longer declares is deleted
under `--target` only when it is named, and the four depend on one
another, so all four are named; the health executable is named so that
the device stops reading the retired unit.

**The engine deletes a named resource only when nothing outside the
targets still depends on it in the state**, and the state holds each
resource's dependencies as the program declared them when it last wrote
that resource. The overlay daemon's machine waits on the routing
component, and a dependency on a component reaches the engine as one on
each resource under it, so the machine's files and image name the
retired four. Left out of the targets, they keep naming them, and the
run plans no delete at all. Targeted, each is written with the
dependencies the program declares now, and has no change of its own
to plan. They are read off the state rather than written out, because
the state that earlier runs wrote is the one place they are spelled:
nothing the program declares now names a retired resource, and a list
copied from one state goes stale with any change to what waits on the
routing component. `stack export` reads the state and writes nothing.

The preview and the apply take the same targets, so the list is built
once; the preview plans one create, one update and four deletes, and
nothing else:

```sh
RETIRED=(
    'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$kluster:gateway:SiteRouting$pulumi-python:dynamic/device_files:DeviceFile::kluster-routing-unit-frr-config.service'
    'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$kluster:gateway:SiteRouting$pulumi-python:dynamic/device_files:DeviceFile::kluster-routing-config'
    'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$kluster:gateway:SiteRouting$pulumi-python:dynamic/device_files:DeviceFile::kluster-routing-bin-frr-config.sh'
    'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$kluster:gateway:SiteRouting$pulumi-python:dynamic/device_files:DeviceDirectory::kluster-routing-skeleton-frr'
)
DEPENDENTS=($(mise x uv -- uv run ci-stack physical stack export | mise x -- jq -r --args '.deployment.resources[]
    | select(.urn | IN($ARGS.positional[]) | not)
    | select([.parent, .deletedWith, .dependencies[]?, .propertyDependencies[]?[]]
        | any(.[]; IN($ARGS.positional[])))
    | .urn' "${RETIRED[@]}"))
RETIRE=(
    -t 'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$kluster:gateway:SiteRouting$pulumi-python:dynamic/unifi_bgp:BgpConfiguration::kluster-routing-bgp'
    -t 'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$pulumi-python:dynamic/device_files:DeviceFile::kluster-bin-gateway-health'
)
for urn in "${RETIRED[@]}" "${DEPENDENTS[@]}"; do RETIRE+=(-t "$urn"); done
printf '%s\n' "${DEPENDENTS[@]}"    # the overlay daemon's machine: its files and its image
mise x uv -- uv run ci-stack physical preview "${RETIRE[@]}"
mise x uv -- uv run ci-stack physical up "${RETIRE[@]}"
```

**It stops**, and nothing is deleted in the console, on either of two
readings. A run that fails with `site default holds … after its POST`,
and whose rerun refuses the configuration it finds on the site, has met a
configuration the controller stores other than as sent, which is the
provider's to fix (`kluster.providers.unifi_bgp`), whatever the rerun's
own line says of the console. A policy rule that moved
(`ip -4 rule show | diff ~/rules.before -` prints anything) is the
failure of `systemd-networkd` in gateway.md §1.2, and its playbook, "The firmware's
policy rules exposed to removal" in gateway.md §3, comes first.

**After the apply**, the controller holds the configuration, switched
on, and the controller runs the suite. From the workstation, with
`ADDR` the address the stack reaches the controller at, a reading that
prints the object's length and not its text, and that hands the key to
`curl` on its standard input as `unifi_v2` in §3 does, so that it is in
no command line:

```sh
mise x uv -- uv run ci-stack physical config get unifiApiKey | sed 's/^/X-API-KEY: /' |
    curl --noproxy '*' -sk -H @- "https://$ADDR/proxy/network/v2/api/site/default/bgp/config" |
    mise x -- jq '[.[] | {_id, enabled, uploaded_file_name, length: (.frr_bgpd_config | length)}]'
# one object, enabled true, kluster-frr.conf
```

and on the device:

```sh
for d in bgpd zebra mgmtd; do
    pids=$(pgrep -x "$d") || { echo "$d not running"; continue; }
    for p in $pids; do
        pp=$(sed -n 's/^PPid:[[:space:]]*//p' "/proc/$p/status")
        echo "$d $(sed -n 's/^Name:[[:space:]]*//p' "/proc/$pp/status")"
    done
done                                                 # every line: ubios-udapi-ser
systemctl list-unit-files 'frr*'                     # 0 unit files listed
diff -r /mnt/.rofs/etc/frr /etc/frr                  # silent
h=$(/data/custom/bin/gateway-health); [ $? -le 1 ] && printf '%s\n' "$h" | grep -cE 'frr-config|routing daemon'   # 0
```

`gateway-health` exits 0 on a healthy device and 1 with its findings
(gateway.md §1.6), so the count is taken only over a run that ended in
either; a run that did not, `gateway-health` missing or cut short,
prints no count and is no reading.

Until the apply's delete of `frr-config.service` lands, the unit's
source is still in the unit store and the unit is inactive, so any run
of `20-units.sh` starts it: a boot, or the hook of a unit or drop-in the
same apply writes, since creates and updates run before deletes.
`frr-config.sh` then finds its source and no stamp, and installs the
configuration and the toggle again before it fails. So the restore's
readings are taken again after the apply, with the stamp's absence
beside them, and the restore is repeated if any of them speaks:

```sh
cmp /mnt/.rofs/etc/frr/frr.conf /etc/frr/frr.conf    # silent
cmp /mnt/.rofs/etc/frr/daemons /etc/frr/daemons      # silent
test ! -e /etc/frr/frr.conf.kluster-applied && echo absent   # absent
```

`/data/custom/frr` and `/data/custom/bin/frr-config.sh` are gone by
then, and `gateway-health` is silent once the suite holds the peer (§5).

**gw-config (yadm) — the whole repository retires.** What it holds and
what holds it now:

| Retiring | Now |
| --- | --- |
| `on_boot.d/10-packages.sh`, `20-units.sh` | rendered by the persistence layer |
| `on_boot.d/30-nspawn-units.sh`, `40-machines.sh` | rendered by the nspawn runtime |
| `on_boot.d/50-authorized-keys.sh` | a unit and an executable in `bin/` |
| `units/udm-boot.service` | vendored template, upstream pin in its header |
| `units/nspawn-bridge-watchdog.service`, `bin/nspawn-bridge-watchdog.sh` | the runtime's unit and executable |
| `nspawn/*.nspawn` | one settings file per machine, rendered |
| `authorized_keys.d/kluster-physical.pub` | constructor data of the keys component |
| `caddy/Caddyfile`, `caddy/resolv.conf` | two rendered files the machine mounts |
| `secrets/cf_token` | the minted token, delivered as a device secret |
| `deploy.sh` and the daily drift check | `pulumi preview`, which diffs the device itself |
| the daily check's runtime readings: machines, boot chain, offline package cache | `gateway-health` on the device, which runs `10-packages.sh --check` for the cache, read daily by `check-gateway` on the homelab host (gateway.md §1.6) |
| `backups/adguard-*` | the state directory, which is now the persisted thing; the rewrites in it are the `dns` stack's declaration. `gateway-backup-pull` copies the controller's autobackups into `~/.config/gw-backups` |
| `backups/machines-manifest.txt` | the declaration: pins, machine set and settings are all in the program |

Nothing reads or writes `~/.config/gw-config` once the old check is
gone, so the directory is deleted whole then, and its `backups/` stays
in yadm's history. **Done on 2026-12-04** for its AdGuard part: the
resolvers' settings files and `backups/adguard-*` are deleted
(`kluster-ops#1116`).
**The UniFi autobackup relocated before the window** (§3): it is the
recovery path for everything the controller holds that no declaration
covers — device adoption, system settings, admin
accounts — so it outlives the repository that happened to store it, and
`gateway-backup-pull` keeps it in `~/.config/gw-backups`.

**homelab-containers** keeps building and publishing the images and stops
pushing them: a root filesystem is delivered as a digest-pinned artifact
the device pulls itself, so the repository's device-push recipe retires
with a pointer to that, and the `.old` rollback copies it left beside
each tree go with it.

**The reconciler that calls that recipe retires with it, and the old
check with them.** `bin/check-gw` and `bin/autodeploy-containers` live in homelab-ops
and their timers in yadm, so their removal is made of edits outside
this repository:

-   homelab-ops drops `bin/check-gw` and `bin/autodeploy-containers`;
-   the yadm `##h` alternates of `check-gw.timer`,
    `autodeploy-containers.timer` and their services go with the
    scripts;
-   the homelab-ops pin in yadm's mise configuration moves to the commit
    that carries the change, in the same sitting.

**Done on 2026-12-04**: homelab-ops drops both scripts
(Aetf/homelab-ops@d8d0166), the pin in yadm's mise configuration names
that commit, and the units and timers are gone from yadm
(`kluster-ops#1116`).

**This document retires with the old trackers' removal commits.** It
describes a move that happens once and the bring-up steps that follow
it once; the layout it moves to is described where the device is
(gateway.md §1), so the change that marks rule 0.3's gw-config row done
deletes this file as well (`kluster-ops#79`). The procedures §8 uses
that run again later are written where they outlive it, and §8 points
at them: replacing CI's overlay identities in credentials.md §4.1
(stage 10), re-attaching a node volume through the program in
declarative/physical.md §6, reading etcd's fsync latency in
declarative/physical.md §6, and removing a DS in declarative/dns.md
§1.3. The procedures written here that outlive it, entering a DS record
(§8.4) among them, move out first (`kluster-ops#654`).

## 8. The rest of the bring-up

The first milestone's steps that follow the ceremony (gateway.md §2.5)
and are not the gateway's. Each runs from the operator's workstation,
from the root of the checkout that holds `.credentials/`, and none of
them touches the device or §6's rollback. §8.1 runs once step 5 has passed and the ceremony's step 3
has written the talosconfig; §8.2 and
§8.3 run in one sitting, so that no merge lands between them, after the
ceremony's step 4 and after gateway.md §2.4.2 has passed — its §2.4.1
passed before the window (§3), and §8.3 is where its items 4 and 7 are
read; §8.4 follows §8.2 zone by zone. §3's update window holds for every one of
them.

### 8.1 Verifications that need no network plugin

declarative/physical.md §6 lists the bring-up verifications. Those that
exercise Cilium wait for `k8s-base` and belong to the verification gate
after it (cluster/migration.md §1, item 4 of its build order): the
LB-IPAM pool, the balancer's dual-stack listeners and source
preservation, the reserved address's NAT, the MTU over KubeSpan, the
security verifications, and the volume items that need a pod. The rest
need only the nodes, and run now, while the volumes are empty and a
failure costs nothing; among them is declarative/physical.md §6's
fronts item, the `GET /version` on 6443 at each of the balancer's
addresses, since the API server is on the host network. They share one setup:

```sh
TC=~/.talos/kluster          # the talosconfig the ceremony's step 3 wrote
WORKER=192.168.70.10
ip_of() { mise x uv -- uv run ci-stack physical stack output node_private_ips --json | mise x -- jq -r --arg n "$1" '.[$n]'; }
CP=($(mise x uv -- uv run ci-stack physical stack output node_private_ips --json | mise x -- jq -r '.[]'))
CPS=$(mise x uv -- uv run ci-stack physical stack output node_private_ips --json | mise x -- jq -r '[.[]] | join(",")')
tal() { mise x -- talosctl --talosconfig "$TC" "$@"; }
KC="${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster"   # the workstation's kubeconfig
mkdir -p "$(dirname "$KC")"
(umask 077; mise x uv -- uv run ci-stack physical stack output kubeconfig --show-secrets > "$KC")
```

The talosconfig's one endpoint is the balancer, and its nodes are the
control planes' private addresses and the worker's LAN address, the
same names step 5's health gate uses (`components/talos/`, `TalosDay1`).
The kubeconfig is a cluster-admin credential, so it is written into the
workstation's slot for it and not into a working directory
(credentials.md §4.4). It is written out of `physical`'s output here
because this milestone holds the copy into `k8s-base`'s and `apps`'s
configuration back (§8.3), and `credentials derived sync --only
kubeconfig`, which writes this file in the same run as those copies,
makes them. From that copy on, the sync is what writes and renews the
file (operations.md §2.5), and a setup run on a cluster past it runs
the sync in place of the two lines above. The API server answers
without a network plugin, and the items that read the cluster through
it use this file.

**The launches found capacity, and the machine API reaches every node
through the balancer.**

```sh
for n in "${CP[@]}" "$WORKER"; do tal -n "$n" version --short; done
```

It passes when every node answers with a server version, and the
version is the `versions:talos` pin in `Pulumi.yaml`. Each control
plane that answers is an A1 launch that found capacity. Every answer
came through a control plane: `talosctl` dials only the talosconfig's
endpoint, the balancer, and names the node to whichever control plane
the balancer reached, which forwards the call. For the worker that is
the path over KubeSpan.

**The worker forms the link-local the gateway routes through.**

```sh
tal -n "$WORKER" get addresses -o json \
  | mise x -- jq -r 'select(.spec.family == "inet6" and .spec.scope == "link") | "\(.spec.linkName) \(.spec.address)"'
mise x uv -- uv run python -c 'from kluster import conventions as c; print(c.HOMELAB_NODE_LINK_LOCAL)'
```

It passes when the uplink's line carries the second command's address,
as a `/64`. That address is the next hop the gateway's routing
configuration sets for every IPv6 VIP (gateway.md §1.3), derived from
the MAC the worker's domain declares on the premise that the worker
forms an EUI-64 link-local from it. A different address means that
premise does not hold here, and the gateway's IPv6 routes will point at
an address nothing holds; the session will still come up and report
nothing. It is settled now, while nothing routes through it, and not
once the BGP session is up, where it would show only as an IPv6 VIP
that does not answer.

**etcd's disk** is declarative/physical.md §6's etcd fsync item: each
control plane's share of syncs within 8 ms, off etcd's fsync histogram,
and its count of `slow fdatasync` stalls, recorded beside their baseline
as a diagnostic. Run them here, with the kubeconfig the setup wrote and
with `tal` for `mise x -- talosctl`, over `"${CP[@]}"`. The bring-up
goes on whatever they say, and the item stops only on a control plane
it did not read.

**The node volumes.** Each row of `conventions.NODE_VOLUMES` names a
volume and the node it attaches to:

```sh
mise x uv -- uv run python -c 'from kluster import conventions as c; print(*(f"{v.attached_node} {n}" for n, v in c.NODE_VOLUMES.items()), sep="\n")'
```

The rest of this item runs once per line of that listing. A volume's
Talos name is `u-` and the row's name, and each fact is read off the
resource that holds it, inside its `spec` (the resource's metadata
carries a `phase` of its own):

```sh
V=hath-cache; N=$(ip_of cp1)       # one line of the listing above
H=$(for c in "${CP[@]}"; do [ "$c" != "$N" ] && echo "$c" && break; done)   # a control plane that is not N
vol()  { tal -n "$N" get volumestatus "u-$V" -o json | mise x -- jq -r '.spec.phase'; }
ids()  { local d; d=$(tal -n "$N" get discoveredvolumes -o json) && mise x -- jq -rs --arg l "u-$V" 'map(select(.spec.partition_label == $l) | .spec) | "\(length) found", (.[] | "\(.name) uuid=\(.uuid) partition_uuid=\(.partition_uuid)")' <<<"$d"; }
mnt()  { tal -n "$N" get mountstatus -o json | mise x -- jq -r --arg t "/var/mnt/$V" 'select(.spec.target == $t) | .spec | "\(.source) \(.target) \(.filesystem)"'; }
boot() { tal -n "$N" read /proc/sys/kernel/random/boot_id; }
vol; ids; mnt; boot
```

1.  **Talos provisioned the disk.** `vol` prints `ready`, `mnt` prints
    the mount at `/var/mnt/<name>`, and `ids` prints `1 found` and the
    partition's filesystem UUID and partition UUID; write both down. Discovery may not have
    probed the partition again since Talos formatted it, so on the boot
    that provisioned it `uuid` can be empty; then item 4's reading is the baseline that item 5 compares
    against.
2.  **Detach it**, with `physical`'s own OCI credential:

    ```sh
    VID=$(mise x uv -- uv run ci-stack physical stack export | mise x -- jq -r --arg n "kluster-$V" '.deployment.resources[] | select(.type == "oci:Core/volume:Volume" and .outputs.displayName == $n) | .id')
    credentials derived oci-physical detach "$VID"
    ```

    `detach` waits for the attachment to read `DETACHED` and prints the
    volume with `attached-to=-`. `ids` then prints `0 found`, because
    the partition has left discovery. It counts only what the node
    returned, so a failed read prints no count, and an `ids` without one
    has not read the node. `vol` still prints `ready`: Talos does not evaluate a
    ready volume again when its disk goes, and that is not a fault.
3.  **Reboot the node with the disk gone**, then read the volume and the
    cluster:

    ```sh
    tal -n "$N" reboot
    vol; boot
    tal -n "$H" health --control-plane-nodes "$CPS" --worker-nodes "$WORKER"
    ```

    `vol` prints a phase other than `ready`, and the health check
    passes: **a user volume still waiting for its disk holds up neither
    the boot nor the health gate.** Write down the boot id.
4.  **Re-attach it through the program**, with the procedure of
    declarative/physical.md §6 for this row's `V`, then read it again:

    ```sh
    vol; ids; mnt; boot
    ```

    `vol` prints `ready`, `mnt` the same mount, `ids` the two UUIDs of
    item 1, and `boot` the id of item 3: **the node took the disk up
    while running, without a reboot, and found its own partition rather
    than provisioning another.** While the procedure there has not
    finished, the volume stays detached, which costs nothing while it
    is empty.
5.  **Reboot once more**, `tal -n "$N" reboot`, then `vol; ids`: `ready`
    and the same two UUIDs. **The volume survives a detach, a re-attach
    and a reboot.** The UUIDs are the reading in place of a sentinel
    file, because they answer the item's question more strongly: a new
    partition draws a new GPT GUID and a format a new filesystem UUID,
    and neither depends on a write having reached the disk before a hot
    detach of a filesystem Talos cannot unmount. What a file would add
    is the kubelet's write path through `/var/mnt`, which is the
    deferred pod item.

**The local-path volume.**

```sh
for n in "${CP[@]}" "$WORKER"; do tal -n "$n" get volumestatus u-storage -o json | mise x -- jq -r '.spec.phase'; done
```

It passes on `ready` from every node.

**The node label**, on the Node object rather than in the machine
configuration:

```sh
L=$(mise x uv -- uv run python -c 'from kluster import conventions as c; print(c.NODE_VOLUME_LABEL)')
mise x -- kubectl --kubeconfig "$KC" get nodes -o wide -L "$L"
mise x uv -- uv run ci-stack physical stack output node_private_ips --json
```

It passes when the label's column holds each row's name on the node whose internal address is the private
address of the row's node, and is empty on every other node.

### 8.2 The `dns` stack's first `up`

This `up` is the zones' cutover (sources-of-truth.md, row R1): from it
on, the `dns` stack is what writes every zone, and Aetf/dns, retired
and archived, writes none (note N1 there). The stack refuses until step 5 has published the anchors'
addresses (`_anchor_addresses` in `stacks/dns.py`).

**First, the records already gone live leave state.** The records
Aetf/dns removed after `e865032`, a class of sources-of-truth.md note
N1, are gone from Cloudflare, and no `up` can delete them:
the pinned provider's delete reports the not-found answer as a failure.
A refresh of those records alone drops them, since the provider's read
of a record Cloudflare does not hold removes it from state. It runs
before B6 and the preview, and its plan deletes those records from
state and changes nothing else. From the checkout root:

```sh
urn() { mise x uv -- uv run ci-stack dns stack --show-urns | sed -n "s/.*URN: \(.*::$1\)$/\1/p"; }
mise x uv -- uv run ci-stack dns refresh --target "$(urn 'jiahui\.id-@-a')" --target "$(urn 'jiahui\.id-www-a')"
```

**Then B6, and the records it prints lose `protect`.** The import set
`protect` on every resource it adopted, so a preview that plans the
expected deletes fails at each of them with `cannot be deleted because
it is protected`. B6 (sources-of-truth.md §4) is taken with its output
in `.claude/b6.tsv`, and the protection comes off the records it prints
and no others, by URN:

```sh
mise x uv -- uv run ci-stack dns stack --show-urns \
  | sed -n 's|.*URN: \(.*\$cloudflare:index/dnsRecord:DnsRecord::.*\)$|\1|p' \
  | awk 'NR == FNR {split($0, f, "\t"); b6[f[1]]; next} {n = split($0, u, "::")} u[n] in b6' .claude/b6.tsv - > .claude/b6.urns
wc -l < .claude/b6.tsv; wc -l < .claude/b6.urns
xargs mise x uv -- uv run ci-stack dns state unprotect --yes < .claude/b6.urns
```

The two counts are equal, one URN for each line of B6, before the
unprotect runs. A resource the program still declares keeps its
imported `protect` until the `up`, which sets the `protect` the program
declares: a `Zone` stays protected, since `ManagedZone` declares it so,
and a record or a `ZoneDnssec` loses it, which the plan, the preview's
and the `up`'s alike, shows as 🔓 on its row.

Then the preview:

```sh
mise x uv -- uv run ci-stack dns preview --diff
```

The preview is also the first read of `physical`'s exports by a stack
under the other passphrase. A refusal that names a mapping is that read
failing: it is what a StackReference returns for a secret it cannot
open.

**What the preview must show** is derived from the census rather than
counted, because the counts move with every census change:

-   **No replace anywhere**: no `+-` or `-+` row, and nothing from the
    type move of the zones' component. State holds each zone under the
    component type it had before `ManagedZone` stated its own, and the
    alias carries every one across with nothing replaced
    (Aetf/kluster-ops#478).
-   **The deletes are the records state holds that `zone_records` no
    longer derives**, and nothing else. sources-of-truth.md note N1
    lists them by zone and label, each in a class with the ruling that
    drops it, and its reading B6 prints them from state, taken before
    the preview: every `-` row is a line of B6 and fits a class of N1,
    and every line of B6 is a `-` row.
-   **No `Zone`, `ManagedZone` or `ZoneDnssec` is deleted.** A `Zone` is
    protected, so a run that tries fails there. A `ZoneDnssec` is not
    declared protected, and its delete turns DNSSEC off: on a zone whose
    parent holds a DS, that fails the zone for every validating resolver
    (declarative/dns.md §1.3). A `-` on one stops the run.
-   **The co-host has no delete, and its check is negative**, as N1
    states it: unlimitedcodeworks.xyz's create list holds no `*.zt`
    name and no `archvps.hosts` (rfc-003 §5.3), and no `-` row names
    that zone.
-   **The creates**: the CAA records `ZONE_ISSUERS` implies, in each zone
    whose state lacks them (`components/dns/base.py`); a `ZoneDnssec` in
    each zone whose state holds none, which is every zone whose parent
    holds no DS — peifeng.phd, ucw.phd, jiahui.id and jiahui.love, the
    last of which Cloudflare already signs (Aetf/kluster-ops#601); the
    anchors, `kluster.hosts` with an A and an AAAA and `vip1.hosts` with
    an A, in the primary zone; and any other record the census declares
    and state lacks, such as the `*.zt` names of roster members the
    imported block did not carry (Aetf/kluster-ops#510). The resolvers
    are no part of this step: the `dns` stack's state holds their
    configuration as one `kluster:dns:ResolverConfiguration` per entry
    of `conventions.gateway.RESOLVERS`, each holding the one
    `AdGuardConfiguration` that configures its instance
    (declarative/dns.md §3), written by the
    apply that is sources-of-truth.md R2's flip and not by this one.
-   **The updates** are read row by row: the right side of each field
    is the value of its row in the census.
-   **The anchors carry `physical`'s addresses**: `ci-stack physical stack output
    cluster_endpoint`, `cluster_endpoint_v6` and `vip1` print the values
    their rows show.

A preview that matches all of that is applied, and the `up` shows the
same plan before it asks:

```sh
mise x uv -- uv run ci-stack dns up
```

**It passes on two readings.** The first is the stack against the
zones:

```sh
mise x uv -- uv run ci-stack dns preview --refresh --expect-no-changes
```

It exits zero, or non-zero with `status` on a `ZoneDnssec` as its
only diff, read back as `pending` against the declared `active`, for a
zone whose DS is not at its parent yet. The provider reads the status
Cloudflare reports, so every zone first signed in §8.2 shows it until
§8.4 has run there. The second is what each
zone's own server answers:

```sh
for z in $(mise x uv -- uv run python -c 'from kluster import conventions as c; print(*c.ALL_ZONES)'); do
  ns="$(drill NS "$z" | awk '/^;/ {next} $4 == "NS" {print $5; exit}')"
  printf '%s\tMX: %s\tDNSKEY: %s\n' "$z" \
    "$(drill MX "$z" @"$ns" | awk '/^;/ {next} $4 == "MX" {printf "%s %s;", $5, $6}')" \
    "$(drill DNSKEY "$z" @"$ns" | awk '/^;/ {next} $4 == "DNSKEY" {printf "%s;", $5}')"
done
z=$(mise x uv -- uv run python -c 'from kluster import conventions as c; print(c.ZONE_PRIMARY)')
ns="$(drill NS "$z" | awk '/^;/ {next} $4 == "NS" {print $5; exit}')"
drill A "kluster.hosts.$z" @"$ns"
drill AAAA "kluster.hosts.$z" @"$ns"
drill A "vip1.hosts.$z" @"$ns"
```

Each zone answers the MX records its census rows declare, every zone
answers DNSKEY records with the flags `256` and `257`, and the anchors
answer the addresses `physical` exports. The DKIM reading, X in
sources-of-truth.md §4, prints one digest on every line.

**The way back is forward.** A row the `up` got wrong is corrected in
the census and applied again; that is the ordinary path from here on,
and it is the only one that keeps the `dns` stack and the zones in
agreement. The earlier declaration exists only in Aetf/dns's history,
as `dnsconfig.js` at `47ab103`, the parent of the pointer commit
`fe7cc03` that removed it with every workflow (sources-of-truth.md note
N1). The repository is archived, and an archived repository takes no
push, so that way back starts with lifting the archive. Once the
repository holds a `CLOUDFLARE_API_TOKEN` secret again, a revert of
`fe7cc03` pushed to its `master` restores `dnsconfig.js` and
`push.yml`, and that push runs DNSControl over every zone. Reading C1 (sources-of-truth.md §4)
previews what it would change. It is an emergency measure, and what it
costs is the reason it is one:

-   it recreates every record the `up` deleted, the list in
    sources-of-truth.md note N1;
-   it deletes everything its file does not declare, which includes the
    CAA records and the anchors this `up` created;
-   it leaves DNSSEC as it finds it;
-   and the `dns` stack's state then disagrees with the zones until a
    refresh, so nothing applies `dns` again until it is reconciled. Once
    §8.3 has run, a merge does exactly that, so that way back starts
    with §8.3's own way back.

### 8.3 CI's overlay identities

This is the step that arms CI. Until it runs, `deploy.yml` is disabled,
so a merge starts no deploy at all, and no Environment holds a ZeroTier
identity, so a deploy started by hand would stop at `plan-physical`
(sources-of-truth.md §3). Once it has run, every merge applies `dns`
with no reviewer. That is why it
shares a sitting with §8.2, with no merge between them, and why it
waits for gateway.md §2.4.1 and §2.4.2: the per-run join it hands CI
becomes load-bearing here (gateway.md §2.5).

The identities are three rows of `credentials derived ls`, and each is
synced alone. A bare `credentials derived sync` fills every row it can
obtain, which here would also issue CI a fresh state-backend client
bundle and write the kubeconfig into `k8s-base`'s and `apps`'s stack
files. That copy is not made in this milestone: committed, it would be
an `up` of both stacks with no reviewer, and it is the second
milestone's first step instead (`kluster-ops#77`, operations.md §2.5).
From the checkout root:

```sh
mise x uv -- uv run credentials derived sync --only zerotier-network
mise x uv -- uv run credentials derived sync --only zerotier-identity-physical
mise x uv -- uv run credentials derived sync --only zerotier-identity-dns
```

The first puts `conventions.overlay.NETWORK_ID` into the
`ZEROTIER_NETWORK_ID` secret of the `physical-plan`, `physical` and
`dns` Environments; the second puts the `ci-physical` member's identity,
out of `physical`'s state, into `ZEROTIER_IDENTITY` in `physical-plan`
and `physical`; the third puts the `ci-dns` member's into
`ZEROTIER_IDENTITY` in `dns`. Each resolves, pushes and verifies its
row.

**The reading is the drift check**, which previews every stack with
`--refresh --expect-no-changes`, joins the overlay with the identities
just pushed, and applies nothing (`.github/workflows/drift.yml`):

```sh
mise x -- gh workflow run drift.yml --repo Aetf/kluster
mise x -- gh run list --workflow drift.yml --repo Aetf/kluster --limit 1 --json databaseId,createdAt,status
mise x -- gh run watch <databaseId> --repo Aetf/kluster
mise x -- gh run view <databaseId> --repo Aetf/kluster --json jobs --jq '.jobs[] | .name, (.steps[] | "  \(.conclusion)\t\(.name)")'
mise x -- gh run view <databaseId> --repo Aetf/kluster --log-failed
```

It passes when the `physical` job succeeds, and the `dns` job either
succeeds or fails in its `Refresh and compare` step with §8.2's
`pending` DNSSEC status as its only diff. The step listing is what
tells the two kinds of red apart: a `dns` job red at its join failed to
install its identity, its routes or its path to the resolvers, and one
red at `Refresh and compare` with that diff alone did not. The `physical` job proves its join
twice. Its join step is called with
`wait_for: 10.144.1.1:22 10.144.180.10:22`, the device's shell and the
homelab host's, so it returns only once both answer over the overlay,
printing `10.144.1.1:22 reachable after N attempts, S s` and
`10.144.180.10:22 reachable after N attempts, S s`, and its preview then
dials both. The first of those lines is where gateway.md §2.4 reads
items 4 and 7 on a hosted runner: item 4 passes when it prints, the
first-packet drop having recovered within the wait, and S is item 7's
join latency, the seconds the wait took from `zerotier-cli join`
returning to the connect that answered. Every later `physical` job
prints the same lines. A `physical` join red at `Wait for the target`
names each shell that never answered: the gateway's, a path to the
device that never formed; the homelab host's alone, a path to that
second peer that never formed while the device's did. The `dns` job
proves its own path. Its join installs a host route to each resolver
through the gateway, once the member holds its overlay address,
printing `10.0.5.3/32 via 10.144.1.1 installed` and the same for
`10.0.5.4`, and then waits for the first resolver API to answer,
printing `10.0.5.3:80 reachable after N attempts, S s` or the same for
`10.0.5.4:80` (framework/ci.md §2). That line is the reading of the
run-installed route: it prints only once `ci-dns` is a member Central
admits, the flow rules pass its leg, and the gateway forwards it. A
join red at `Install the run's routes` names a next hop that never came
onto a link, which is a member that was not admitted; one red at
`Wait for the target` names both resolver APIs, which is the gateway
or the path through it. Until §8.4 has run for every zone the `dns`
job stays red at `Refresh and compare`. The `k8s-base` and `apps` jobs
fail, and go on failing until the second milestone's first step copies
the kubeconfig into those stacks (operations.md §2.5); their failure makes the run red and
starts its alert job, which dispatches into the ops repository, where
nothing handles it yet (operations.md §4).

**Then the deploy chain is enabled**, once the reading has passed, and
only then: from here a merge applies.

```sh
mise x -- gh workflow enable deploy.yml --repo Aetf/kluster
mise x -- gh api repos/Aetf/kluster/actions/workflows/deploy.yml --jq .state   # active
```

**The way back** disables the chain again and takes the identities out
of the Environments, so a deploy started by hand also stops at
`plan-physical`:

```sh
mise x -- gh workflow disable deploy.yml --repo Aetf/kluster
mise x -- gh secret delete ZEROTIER_IDENTITY --env dns --repo Aetf/kluster
mise x -- gh secret delete ZEROTIER_IDENTITY --env physical --repo Aetf/kluster
mise x -- gh secret delete ZEROTIER_IDENTITY --env physical-plan --repo Aetf/kluster
mise x -- gh secret list --env dns --repo Aetf/kluster      # and the same for the other two: no ZEROTIER_IDENTITY
```

The network id stays: it opens nothing without an identity. If the
identities themselves are in doubt, they are replaced as credentials.md
§4.1 gives it beside stage 10, which also contains them at Central
first.

### 8.4 The DS records

A zone signed with no DS at its parent is served unvalidated, which is
the state of every zone the `dns` stack signs for the first time in
§8.2. The DS is what validating resolvers then check every answer
against, so **a wrong DS fails the whole zone for every validating
resolver** until it is removed and the parent's TTL for it has run out.
Who puts the DS at the parent is the zone's registrar
(declarative/dns.md §1.3):

-   **jiahui.id is at Namecheap, and its DS is entered by hand**, as
    below, only once the zone's own server answers the key it is for.
-   **Every other zone is at Cloudflare Registrar, which submits the DS
    itself** once Cloudflare signs the zone. Nothing is entered: the
    readings below show that it took, and a DS that has not appeared is
    waited for, since Cloudflare gives one to two days for it and no way
    to control its timing.

**Read the DS from the zone**, at its own server:

```sh
z=<the zone>
ns="$(drill NS "$z" | awk '/^;/ {next} $4 == "NS" {print $5; exit}')"
drill -s DNSKEY "$z" @"$ns"
mise x uv -- uv run ci-stack dns stack export | mise x -- jq -r --arg z "$z" '.deployment.resources[] | select(.urn | endswith("::" + $z + "-dnssec")) | .outputs.ds'
```

`drill -s` prints, after the answer, the DS records equivalent to each
key. The DS is the `; sha256:` line under the key whose answer line
carries the flags `257` (`ksk` in `drill`'s comment): key tag,
algorithm, digest type `2`, digest. The last command prints the DS the
`dns` stack recorded for the zone's `ZoneDnssec`, read out of state
without decrypting anything; the two agree, field for field, the
digest compared without regard to case, since Cloudflare writes it in
upper-case hexadecimal and `drill` in lower-case. Where the parent
already holds a DS, both also agree with what it answers:

```sh
tld=${z##*.}
pns="$(drill NS "$tld" | awk '/^;/ {next} $4 == "NS" {print $5; exit}')"
drill DS "$z" @"$pns"
```

**Enter it at Namecheap**, for jiahui.id: the domain's Advanced DNS
page, its DNSSEC section, a new DS with the key tag, the algorithm, the
digest type and the digest above.

**Check that it took**, with `tld` and `pns` set for this zone as
above:

```sh
drill DS "$z" @"$pns"                   # the parent's DS: the record entered, and its TTL
drill -D SOA "$z" @1.1.1.1              # flags: ... ad
drill -D SOA "$z" @8.8.8.8              # flags: ... ad
```

It passes when the parent answers the DS read from the zone and both
validating resolvers answer `NOERROR` with the `ad` flag set. The
parent can take minutes to publish what Namecheap saved, and a resolver
that cached the zone's earlier unsigned delegation sets `ad` only once
that entry has expired, so a missing `ad` is waited out. A `SERVFAIL`
is not: it is the DS not matching the zone's key, and the way back runs
at once. Write down the TTL the parent's answer carries; it is how long
the way back takes.

Cloudflare clears the zone's `pending` status on a schedule of its own,
usually within the hour, so its DNSSEC panel and the refreshed preview
are read afterward rather than gated on:

```sh
mise x uv -- uv run ci-stack dns preview --refresh --expect-no-changes
```

Once the DS has taken, the panel reads active for the zone and the
preview carries no diff on its `ZoneDnssec`.

**The way back** is the DS removed, as declarative/dns.md §1.3 gives it
for each registrar: by hand at Namecheap for jiahui.id, and DNSSEC
turned off for a zone at Cloudflare Registrar. The zone stays signed
and goes back to unvalidated, and validating resolvers recover once the
parent's TTL for the removed DS has run out. A zone's DNSSEC turned off
is a change under the `dns` stack, whose `ZoneDnssec` declares
`active`, so the refreshed preview above reads it as a diff until the
declaration follows.
