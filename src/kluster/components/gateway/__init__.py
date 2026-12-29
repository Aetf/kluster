"""The gateway: the home site's router, and everything it must be told.

Declared from the `physical` stack (declarative/physical.md §4). `Gateway`
reaches the device through two doors, each with a credential of its own that
the other does not imply:

-   **The device itself, over SSH**, through `kluster.providers.device_files`:
    desired-state files under `/data`, each followed by a hook, and root
    filesystems the device pulls for itself by pin (physical/gateway.md §1).
    The host key the device must present is the pin in `conventions`, and the
    credential that opens the session is the provider's own, read in its
    `configure` and handled by nothing here (framework/pulumi.md §5.2). The
    site's delegated prefix is read over the same session on every run
    (`prefix`).
-   **The UniFi controller, over its API**, for the firewall and the site's
    BGP configuration (`unifi`, `routing`). The API key opens the
    controller's sessions and nothing else, and is read where each session's
    provider is built (style/pulumi.md, "Layering"). These resources live in
    this stack rather than beside the applications whose traffic they admit,
    so a gateway credential never reaches the environment that deploys
    applications (declarative/physical.md §4).

The overlay's own configuration is not under here: it is the `Overlay`
component's, and the two meet only in `conventions`, at the roster's address
for the gateway (physical/gateway.md §2).
"""

from __future__ import annotations

import math
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import timedelta
from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_address
from typing import final

import pulumi

from kluster import conventions
from kluster.components.gateway import access, ddns, nspawn
from kluster.components.gateway.access import AuthorizedKeys, PublicKey
from kluster.components.gateway.container import (
    CaddyService,
    Container,
    OverlayDaemon,
    ResolverService,
    ServiceDeclaration,
)
from kluster.components.gateway.ddns import DynamicDns, UplinkTarget, uplink_targets
from kluster.components.gateway.nspawn import WATCHDOG_UNIT, NspawnRuntime
from kluster.components.gateway.persistence import (
    NETWORKD_UNIT,
    PACKAGES_SCRIPT,
    TEMPLATE_PACKAGE,
    UDM_BOOT_UNIT,
    DevicePersistence,
    on_boot_path,
)
from kluster.components.gateway.prefix import WAN_INTERFACE, held_prefix
from kluster.components.gateway.routing import RoutingSession, SiteRouting
from kluster.components.gateway.unifi import SiteFirewall, port_mapping
from kluster.lib import templates
from kluster.providers import pd_lease
from kluster.providers.device_files.provider import Connection, DeviceFile
from putils import Component

#: The declaration types a `Gateway` is built from are re-exported here, so
#: that wiring the gateway is one import.
__all__ = (
    'BACKUP_PULL_PACKAGES',
    'DEFERRED',
    'DELIVERED_UNITS',
    'DEVICE_BASE',
    'FIRMWARE_INSTALLED',
    'FIRMWARE_RECORD',
    'HEALTH_PROGRAM',
    'NETWORKD_CONFIG',
    'NETWORK_BRIDGES',
    'OFFER_AGE',
    'PLAYBOOKS',
    'POLICY_RULE_FAMILIES',
    'PUBLIC_RESOLVER',
    'PYTHON',
    'PYTHON_MIN_MINOR',
    'SYSTEMD_TERMINATE_RELEASE',
    'UPDATE_SETTINGS',
    'VTYSH',
    'ZEROTIER_CLI',
    'CaddyService',
    'DeviceBase',
    'DynamicDns',
    'Gateway',
    'OverlayDaemon',
    'Playbooks',
    'PublicKey',
    'ResolverService',
    'RoutingSession',
    'UplinkTarget',
    'gateway_address',
    'health_program',
    'uplink_targets',
)

#: What the device must hold for a consumer off it: `rsync`, which the homelab
#: host's backup pull runs on this end of its session (physical/gateway.md
#: §1.2, §1.6).
BACKUP_PULL_PACKAGES: tuple[str, ...] = ('rsync',)

#: The read-only executable that reads the device against this declaration,
#: for the homelab host's daily check over SSH: an executable with no unit
#: (physical/gateway.md §1.2, §1.6).
HEALTH_PROGRAM = 'gateway-health'

#: The units the persistence layer delivers, which the health reading holds
#: enabled and active (physical/gateway.md §1.6). A unit delivered through the
#: mechanism and missing here is one nothing reads, and the gateway suite
#: compares this against every unit source the program declares.
DELIVERED_UNITS: tuple[str, ...] = (UDM_BOOT_UNIT, WATCHDOG_UNIT, access.CONVERGER_UNIT, ddns.UNIT)

#: The controller's database, `unifi-network`, as the device's own PostgreSQL
#: client reaches it: `psql`, as the account its server admits over the socket
#: without a password. The session is read-only, so the server refuses a
#: statement that writes.
PSQL = 'psql'
CONTROLLER_DB_USER = 'postgres'
CONTROLLER_DB = 'port=5434 dbname=unifi-network options=-cdefault_transaction_read_only=on'

#: What the health reading asks the controller's database for: each network
#: object that opts in to the controller's UPnP and NAT-PMP service, as its
#: subnet in the controller's spelling (the gateway's address and the prefix)
#: and its name, a tab between them. It reads and writes nothing else.
UPNP_QUERY = (
    "select concat(ip_subnet, E'\\t', name) from config.network_conf "
    "where (dynamic_part->>'upnp_lan_enabled')::boolean order by name"
)

#: The kernel's log on the device, as the firmware's syslog writes it: one line
#: per message, its time first in RFC 3339. The health reading reads the WAN
#: port's losses of carrier off it, and off the files rotated out of it beside
#: it, each named for it with a number or a date after a `.` or a `-`
#: (physical/gateway.md §1.6, reading 11).
KERNEL_LOG = '/var/log/kern.log'

#: The most time between two starts of the homelab host's daily check: a day at
#: its longest, the timer's random delay and its accuracy (physical/gateway.md
#: §1.6, reading 11). The timer is homelab-ops's, so this is a fact about it, and
#: moves with its schedule.
CHECK_SPACING = timedelta(hours=25) + timedelta(minutes=10) + timedelta(minutes=1)

#: How far back the health reading reads the WAN port's losses of carrier: twice
#: `CHECK_SPACING`, taken up to the whole hour, so that a loss one run missed, or
#: read and could not mail, is in the next run's reading.
CARRIER_WINDOW = timedelta(hours=math.ceil(2 * CHECK_SPACING / timedelta(hours=1)))

#: The address families in each of which the health reading holds a policy
#: rule that looks up the main table (physical/gateway.md §1.6, reading 7).
POLICY_RULE_FAMILIES: tuple[str, ...] = ('4', '6')

#: The name `systemd-analyze cat-config` reads networkd's configuration by,
#: main file and drop-ins together in the order networkd applies them.
NETWORKD_CONFIG = 'systemd/networkd.conf'

#: The routing table a policy rule must look up for the gateway to route its
#: own packets. The name is the kernel's.
_MAIN_TABLE = 'main'

#: Every network on the site's delegated prefix that this program declares or
#: names a host's global address on, and the bridge the device carries it on.
#: Each one's /64 is the firmware's assignment, which the run reads off the
#: device with the prefix (`prefix`), and the health reading holds its bridge
#: to that /64 (physical/gateway.md §1.6, reading 9).
NETWORK_BRIDGES: Mapping[conventions.SiteNetwork, str] = {
    conventions.CLUSTER_VLAN: 'br7',
    conventions.SERVER_LAN: 'br0',
}


def gateway_address(subnet: IPv6Network) -> IPv6Address:
    """The address the gateway gives itself on a /64 of the delegated prefix: the subnet's first.

    That is the firmware's choice rather than this program's, read on the
    device on every bridge the prefix numbers (physical/gateway.md §1.6).
    """
    return subnet.network_address + 1


#: Where the overlay image installs its client, which the health reading runs in
#: the member's mount namespace, entered through the machine's leader
#: (physical/gateway.md §1.6, reading 4).
ZEROTIER_CLI = '/usr/sbin/zerotier-cli'

#: The routing suite's shell, which the health reading asks the BGP daemon
#: through. The firmware ships it on the device's `PATH` beside the suite it
#: runs for the controller (physical/gateway.md §1.3).
VTYSH = 'vtysh'


@final
@dataclass(frozen=True)
class DeviceBase:
    """The base under the vendor's firmware that this program is written for (physical/gateway.md §1).

    These are the facts a firmware update can move that something here
    depends on, and nothing else about the device. The health reading
    compares each with the device (§1.6, reading 6), and a mismatch is the
    finding whose playbook is §3's "The device's base moved".
    """

    #: The Debian major release, which `/etc/debian_version` starts with: the
    #: release whose dash `mise.toml`'s `http:dash` pin follows.
    debian_release: str
    #: The version of the `dash` package, Debian revision included, as
    #: `dpkg-query -W -f '${Version}' dash` prints it: the version whose amd64
    #: build `mise.toml`'s `http:dash` pin installs.
    dash_version: str
    #: What `readlink -f /bin/sh` resolves to: the shell the device runs its
    #: `#!/bin/sh` scripts under, which the suite's shell for their templates
    #: stands in for (`tests/device_shell.py`).
    shell: str
    #: Whether the device's systemd is `SYSTEMD_TERMINATE_RELEASE` or later,
    #: whose `machinectl terminate` signals `systemd-nspawn` instead of stopping
    #: the machine's unit: the side of that release physical/gateway.md §1's
    #: account of a machine's restarts is written for.
    terminate_signals_nspawn: bool


#: The systemd release from which `machinectl terminate` signals
#: `systemd-nspawn` rather than stopping the machine's unit (physical/gateway.md
#: §1).
SYSTEMD_TERMINATE_RELEASE = 258

#: The Python 3 interpreter the firmware ships and `kluster-ddns` runs under,
#: and the minimum Python 3 minor release its syntax requires
#: (physical/gateway.md §1.6, reading 6).
PYTHON = 'python3'
PYTHON_MIN_MINOR = 12

#: The public resolver the health reading asks for the `A` and `AAAA` records
#: `kluster-ddns` keeps, so that the answer is what a client away from home gets
#: (physical/gateway.md §1.6, reading 14).
PUBLIC_RESOLVER = '1.1.1.1'

#: The device's base, as read on the device (physical/gateway.md §1). It moves
#: last in §3's "The device's base moved", once what depends on it has moved:
#: moved alone, it silences the finding and leaves the dash pin behind. Its
#: `dash_version` cannot move alone: `tests/test_dash_pin.py` holds it equal to
#: the pin's version.
DEVICE_BASE = DeviceBase(
    debian_release='13', dash_version='0.5.12-12', shell='/usr/bin/dash', terminate_signals_nspawn=False
)

#: The console's own record of its last check for a release of UniFi OS, which
#: holds its update settings as well, and a token (physical/gateway.md §1.6,
#: readings 12 and 13).
FIRMWARE_RECORD = '/data/unifi-core/config/firmware.yaml'

#: The installed release, spelled as `FIRMWARE_RECORD` spells the offered one
#: at `_OFFERED_BUILD`.
FIRMWARE_INSTALLED = '/usr/lib/version'

#: The keys of `FIRMWARE_RECORD` an offer is read from: the release as the
#: vendor names it, the same release as `FIRMWARE_INSTALLED` spells one, and
#: when the console fetched the record, in milliseconds since the epoch.
_OFFERED_RELEASE = 'latest.version'
_OFFERED_BUILD = 'latest.tags.ubnt_version'
_OFFER_CACHED = 'latest.cachedAt'
_OFFER_KEYS = (_OFFERED_RELEASE, _OFFERED_BUILD, _OFFER_CACHED)

#: How old the console's record may be and still say what is offered: three
#: times the day the console takes between two fetches of it.
OFFER_AGE = timedelta(hours=72)

#: How far ahead of the device's clock the record's time may stand.
_OFFER_AHEAD = timedelta(hours=1)

#: What the console's update settings are declared to be, each by its key in
#: `FIRMWARE_RECORD`: the vendor's Official channel, no update scheduled, and
#: a console update that carries no application's with it (operations.md §1,
#: the UDM firmware row). The console holds them, and the reading holds the
#: console to them.
UPDATE_SETTINGS: Mapping[str, str] = {
    'releaseChannel': 'release',
    'autoUpdate.schedule': 'null',
    'autoUpdate.includeApplications': 'false',
}

#: The releases of UniFi OS offered to the gateway and not taken, each as the
#: finding quotes it and with its reason in a comment beside it
#: (physical/gateway.md §3, "A release offered to the gateway"). The health
#: reading passes over an offer of one, and reports any other. An entry goes
#: once the console no longer offers its release (operations.md §2.10).
DEFERRED: frozenset[str] = frozenset()


@final
@dataclass(frozen=True)
class Playbooks:
    """The playbook each finding of the health reading names: a bullet title of physical/gateway.md §3.

    A finding ships with its playbook (architecture.md §4.3), so each title is
    spelled exactly as the bullet in that section, and the suite holds every
    title the executable prints to one of them.
    """

    machine: str = 'A declared machine not running'
    port: str = "A machine's port off its bridge"
    boot_chain: str = "The boot chain's last run failed"
    unit: str = 'A delivered unit disabled or failed'
    routing: str = 'The routing daemon not holding the declared peer'
    overlay: str = 'ZeroTier container down on the UDM'
    packages: str = 'The offline cache would not carry an offline boot'
    base: str = "The device's base moved"
    networkd: str = "The firmware's policy rules exposed to removal"
    prefix: str = "The site's delegated prefix rotated"
    lease: str = 'The PD lease no longer reads as declared'
    upnp: str = 'UPnP answers other networks than rule 8 names'
    carrier: str = 'The WAN port lost carrier'
    offer: str = 'A release offered to the gateway'
    offer_unread: str = "The console's offer unreadable"
    updates: str = "The console's update settings moved"
    uplink: str = 'A public name of the home off the WAN address'


PLAYBOOKS = Playbooks()


def _eui64_iid_hextets(mac: str) -> str:
    """The low four hex groups of the modified EUI-64 address formed from `mac`."""
    return ':'.join(conventions.eui64_address(IPv6Network('::/64'), mac).exploded.split(':')[4:])


def health_program(
    *,
    caddy: CaddyService,
    resolvers: Sequence[ResolverService],
    overlay_daemon: OverlayDaemon,
    peer: IPv4Address,
    delegated: Mapping[str, IPv6Network],
    uplinks: Sequence[UplinkTarget],
    packages_script: str = on_boot_path(PACKAGES_SCRIPT),
    root: str = '',
) -> str:
    """The executable that reads the device against the declaration, rendered from the declaration.

    What it reads, and which finding each mismatch is, is physical/gateway.md
    §1.6. It is rendered from: the declarations `Gateway` builds its machines
    from; `DELIVERED_UNITS`; `peer`, the routing session's neighbor, held at
    the cluster's AS; `DEVICE_BASE`; `nspawn.FOREIGN_MANAGEMENT`, so the
    networkd drop-in and its reading cannot part; `delegated`, each bridge on
    the site's delegated prefix with the /64 the run read for it; the
    networks the census's port-mapping row names (`port_mapping`);
    `WAN_INTERFACE`, the port whose losses of carrier it reads, and whose
    address it holds each of `uplinks` to; `DEFERRED`,
    the offered releases it passes over; and `UPDATE_SETTINGS`. The lease
    reading belongs to the PD lease read's layer (`kluster.providers.pd_lease`),
    which goes once a controller field carries the held prefix; the UPnP
    reading belongs to the layer physical/gateway.md §4.2 rule 8 lists, which
    goes once the pinned provider's network update keeps the fields it does
    not model. Each reading leaves with its layer.

    `packages_script` is where the boot chain holds `10-packages.sh`, and
    `root` the tree the base's files, the PD lease, the kernel's log and the
    console's record are read under, empty for the device's own. Both
    default to the device's paths, and are parameters so the executable can
    be run against a tree that is not a device.

    `--state` makes the readings that hold the device to the declaration
    alone: it leaves out those of the device's record of its past, the WAN
    port's carrier among them, and the console's offer.

    `--certificates` lists the proxy's address with one name per site block
    of its `Caddyfile`, each block being one wildcard certificate.
    """
    machines = (caddy, *resolvers, overlay_daemon)
    names = (conventions.gateway.VHOST_CONTROLLER, *(vhost.host for vhost in caddy.legacy[:1]))
    # Every value is quoted for the shell here, so the file splices it as it is.
    return templates.render(
        TEMPLATE_PACKAGE,
        f'templates/{HEALTH_PROGRAM}.j2',
        cluster=conventions.CLUSTER_NAME,
        machine_units=tuple(shlex.quote(machine.unit_name) for machine in machines),
        # Each machine on a bridge as three words: its unit, its name, and its bridge.
        bridged_machines=tuple(
            ' '.join(shlex.quote(word) for word in (machine.unit_name, machine.service.name, machine.bridge))
            for machine in machines
            if machine.bridge is not None
        ),
        overlay_unit=shlex.quote(overlay_daemon.unit_name),
        overlay_machine=shlex.quote(overlay_daemon.service.name),
        zerotier_cli=shlex.quote(ZEROTIER_CLI),
        units=tuple(shlex.quote(unit) for unit in DELIVERED_UNITS),
        boot_chain_unit=shlex.quote(UDM_BOOT_UNIT),
        vtysh=shlex.quote(VTYSH),
        peer=shlex.quote(str(peer)),
        peer_asn=conventions.CLUSTER_ASN,
        packages_script=shlex.quote(packages_script),
        packages_check=shlex.quote(f'{PACKAGES_SCRIPT} --check'),
        certificates=tuple(shlex.quote(f'{caddy.service.address} {name}') for name in names),
        root=shlex.quote(root),
        debian_version=shlex.quote(f'{root}/etc/debian_version'),
        bin_sh=shlex.quote(f'{root}/bin/sh'),
        debian_release=shlex.quote(DEVICE_BASE.debian_release),
        dash_version=shlex.quote(DEVICE_BASE.dash_version),
        shell=shlex.quote(DEVICE_BASE.shell),
        systemd_release=SYSTEMD_TERMINATE_RELEASE,
        terminate_signals_nspawn=DEVICE_BASE.terminate_signals_nspawn,
        python=shlex.quote(PYTHON),
        python_min_minor=PYTHON_MIN_MINOR,
        rule_families=tuple(shlex.quote(family) for family in POLICY_RULE_FAMILIES),
        main_table=shlex.quote(_MAIN_TABLE),
        networkd_unit=shlex.quote(NETWORKD_UNIT),
        networkd_config=shlex.quote(NETWORKD_CONFIG),
        networkd_section=shlex.quote(nspawn.NETWORKD_SECTION),
        networkd_settings=tuple(
            shlex.quote(f'{option}={value}') for option, value in nspawn.foreign_management_settings()
        ),
        # Each network on the delegated prefix as three words: its bridge, the
        # gateway's address on the /64 the run read for it, and that /64.
        delegations=tuple(
            ' '.join(
                shlex.quote(word) for word in (bridge, f'{gateway_address(subnet)}/{subnet.prefixlen}', str(subnet))
            )
            for bridge, subnet in delegated.items()
        ),
        pd_leases=shlex.quote(f'{root}{pd_lease.LEASES}'),
        wan=shlex.quote(WAN_INTERFACE),
        # Each public home name as three words: FQDN, bridge interface, and EUI-64 IID hextets.
        uplink_targets=tuple(
            ' '.join(shlex.quote(word) for word in (target.name, target.bridge, _eui64_iid_hextets(target.mac)))
            for target in uplinks
        ),
        public_resolver=shlex.quote(PUBLIC_RESOLVER),
        kernel_log=shlex.quote(f'{root}{KERNEL_LOG}'),
        carrier_hours=CARRIER_WINDOW // timedelta(hours=1),
        check_spacing=CHECK_SPACING // timedelta(seconds=1),
        # The subnets the controller's UPnP service answers, zero-based, from the
        # census's port-mapping row: one word each, and all of them as one.
        upnp_subnets=tuple(shlex.quote(str(network.v4)) for network in port_mapping().networks),
        upnp_wanted=shlex.quote(' '.join(str(network.v4) for network in port_mapping().networks)),
        # The command that answers which networks opt in to it. The query is an
        # argument and not standard input, where `psql` exits 0 on a query the
        # server refuses.
        upnp_read=' '.join(
            shlex.quote(word)
            for word in ('runuser', '-u', CONTROLLER_DB_USER, '--', PSQL, '-XAt', CONTROLLER_DB, '-c', UPNP_QUERY)
        ),
        firmware_record=shlex.quote(f'{root}{FIRMWARE_RECORD}'),
        firmware_installed=shlex.quote(f'{root}{FIRMWARE_INSTALLED}'),
        # Every key read out of the console's record, as one word.
        firmware_keys=shlex.quote(' '.join((*_OFFER_KEYS, *UPDATE_SETTINGS))),
        offer_keys=tuple(shlex.quote(key) for key in _OFFER_KEYS),
        release_key=shlex.quote(_OFFERED_RELEASE),
        build_key=shlex.quote(_OFFERED_BUILD),
        cached_key=shlex.quote(_OFFER_CACHED),
        offer_age_hours=OFFER_AGE // timedelta(hours=1),
        offer_ahead=_OFFER_AHEAD // timedelta(seconds=1),
        deferred=tuple(shlex.quote(release) for release in sorted(DEFERRED)),
        update_settings=tuple(shlex.quote(f'{key}={value}') for key, value in UPDATE_SETTINGS.items()),
        playbooks={field: shlex.quote(title) for field, title in asdict(PLAYBOOKS).items()},
    )


def url_host(host: str) -> str:
    """`host` as a URL's authority spells it: an IPv6 literal in brackets, an IPv4 literal or a name as given.

    The two doors read one value, held bare: the shape an SSH session dials,
    and the only one the stack's `gatewayBootstrapHost` guard admits. The URL
    is the one place that adds the brackets. A zoned literal (`fe80::1%eth0`)
    comes back with its zone unescaped, which the provider's URL parser
    refuses; the gateway is dialed at a LAN leg's literal or at its overlay
    address (physical/gateway.md §2.5), neither of them link-local.
    """
    try:
        literal = ip_address(host)
    except ValueError:
        return host
    return f'[{host}]' if isinstance(literal, IPv6Address) else host


class Gateway(Component, pulumi_type='kluster:gateway:Gateway'):
    """The device and its controller: the two doors, and what is behind each."""

    def __init__(
        self,
        name: str,
        *,
        host: str,
        caddy: CaddyService,
        resolvers: Sequence[ResolverService],
        overlay_daemon: OverlayDaemon,
        routing: RoutingSession,
        uplink_token: pulumi.Input[str],
        keys: Sequence[PublicKey],
        site: str,
        peer_on_worker: bool = False,
        static_hosts: Mapping[str, IPv4Address | IPv6Address],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        """Declare the gateway.

        `host` is where the device answers today, and both doors dial it:
        during a first bring-up a LAN address, otherwise the gateway's overlay
        address (physical/gateway.md §2.5). The host key the device must
        present is `conventions.gateway.HOST_KEY`, a pin a preview shows
        (declarative/physical.md §4), and the client credential that answers
        it is the provider's own (framework/pulumi.md §5.2); neither is a
        parameter.

        `uplink_token` is the Cloudflare token the gateway keeps the home's
        public names with (physical/gateway.md §4.2 rule 9).

        `keys` are the public keys the device's one account accepts, this
        program's own among them (physical/gateway.md §1.4).

        The site's delegated prefix is read off the device on every run
        (`prefix`), and four values leave the component from it:
        `delegated_prefix`, the prefix with its length; `held_subnets`, the
        /64s the site's networks hold on it; `worker_gua`, the cluster
        network's /64 with the EUI-64 of the worker's MAC; and `host_guas`, by
        its label the global address of each host the internet reaches by ssh,
        formed the same way on the host's own network. A lease with no line for
        a declared network's bridge refuses the run, naming both.

        `peer_on_worker` says the bulk-transfer application runs on the worker,
        and declares the IPv4 forward of its peer port; `False`, the default,
        declares none (physical/gateway.md §4.2 rule 6).

        `static_hosts` is the site's roll of literal name-to-address entries on
        the device's own resolver, which the firewall component declares.
        """
        super().__init__(name, opts=opts)
        connection = Connection(
            host=host,
            host_key=conventions.gateway.HOST_KEY,
            username=conventions.gateway.SSH_USER,
        )

        # The mechanism under everything else on the device (physical/gateway.md
        # §1.2). Its package set is the union of what its consumers require,
        # each stating its own.
        self.persistence = DevicePersistence(
            f'{name}-persistence',
            connection=connection,
            packages=(*NspawnRuntime.REQUIRED_PACKAGES, *BACKUP_PULL_PACKAGES),
            opts=self.child_opts(),
        )
        # The framework the services run on, told nothing about them: what
        # machines exist is what the `Container` declarations below put on the
        # disk (physical/gateway.md §1.1).
        self.runtime = NspawnRuntime(f'{name}-nspawn', mechanism=self.persistence, opts=self.child_opts())

        def machine(declaration: ServiceDeclaration, after: Sequence[pulumi.Resource] = ()) -> Container:
            return Container(
                f'{name}-{declaration.service.name}',
                declaration=declaration,
                runtime=self.runtime,
                connection=connection,
                after=after,
                opts=self.child_opts(),
            )

        proxy = machine(caddy)
        # The resolvers go one at a time, each behind the one declared before
        # it, so a change that moves every pin never restarts them together.
        # The next one starts moving once systemd reports the one before it
        # active, not once that one answers on port 53 (physical/gateway.md
        # §1.1).
        ordered: list[Container] = []
        for declaration in resolvers:
            ordered.append(machine(declaration, after=ordered[-1:]))
        self.resolvers: tuple[Container, ...] = tuple(ordered)
        self.containers: tuple[Container, ...] = (proxy, *self.resolvers)
        # The controller answers on the gateway itself, so its URL is built
        # from the address the shell dials rather than recorded beside it.
        api_url = f'https://{url_host(host)}'

        # The prefix the ISP delegates and the /64 the firmware gave each
        # declared network on it, read over the same session on every run, and
        # the worker's address on the cluster network's.
        held = held_prefix(f'{name}-prefix', connection=connection, bridges=NETWORK_BRIDGES, opts=self.child_opts())
        self.prefix_read = held.read
        self.delegated_prefix: pulumi.Output[str] = held.prefix
        self.held_subnets: pulumi.Output[list[str]] = held.subnets
        cluster_bridge = NETWORK_BRIDGES[conventions.CLUSTER_VLAN]
        self.worker_gua: pulumi.Output[str] = held.declared.apply(
            lambda subnets: str(conventions.eui64_address(subnets[cluster_bridge], conventions.HOMELAB_NODE_MAC))
        )

        ssh_hosts = tuple(host for host, _ in conventions.hosts.ssh_entries())
        targets = uplink_targets(NETWORK_BRIDGES)
        self.host_guas: pulumi.Output[dict[str, str]] = held.declared.apply(
            lambda subnets: {
                host.label: str(conventions.eui64_address(subnets[NETWORK_BRIDGES[host.at.network]], host.at.mac))
                for host in ssh_hosts
            }
        )

        # The site's routing, which the controller holds (physical/gateway.md
        # §1.3), who may open a session on the device (§1.4), and the dynamic
        # DNS daemon keeping `A` and `AAAA` for the home's public names (§4.2
        # rule 9).
        self.routing = SiteRouting(
            f'{name}-routing', api_url=api_url, site=site, session=routing, opts=self.child_opts()
        )
        self.access = AuthorizedKeys(
            f'{name}-access',
            connection=connection,
            mechanism=self.persistence,
            keys=keys,
            opts=self.child_opts(),
        )
        self.ddns = DynamicDns(
            f'{name}-ddns',
            connection=connection,
            mechanism=self.persistence,
            targets=targets,
            token=uplink_token,
            opts=self.child_opts(),
        )
        self.firewall = SiteFirewall(
            f'{name}-firewall',
            api_url=api_url,
            site=site,
            peer_on_worker=peer_on_worker,
            static_hosts=static_hosts,
            opts=self.child_opts(),
        )

        # The device read against this declaration (physical/gateway.md §1.6),
        # delivered before the overlay member for the reason that member is
        # last.
        self.health: DeviceFile = self.persistence.executable(
            HEALTH_PROGRAM,
            held.declared.apply(
                lambda subnets: health_program(
                    caddy=caddy,
                    resolvers=resolvers,
                    overlay_daemon=overlay_daemon,
                    peer=routing.neighbor,
                    delegated=subnets,
                    uplinks=targets,
                )
            ),
            opts=self.child_opts(),
        )

        # Last, behind every other child of this component: any resource's
        # session may ride the tunnel this container carries, so restarting it
        # before the last write has landed severs the apply (physical/gateway.md
        # §1.1).
        self.overlay_daemon = Container(
            f'{name}-{overlay_daemon.service.name}',
            declaration=overlay_daemon,
            runtime=self.runtime,
            connection=connection,
            after=(
                self.persistence,
                self.prefix_read,
                self.runtime,
                *self.containers,
                self.routing,
                self.access,
                self.ddns,
                self.firewall,
                self.health,
            ),
            opts=self.child_opts(),
        )

        self.register_outputs({})
