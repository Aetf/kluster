"""One container service on the device: the machine it is, and the files it reads.

A workload on the nspawn runtime (`nspawn`). Everything a machine is lives in
its own directory under the custom root: the root filesystem unpacked from its
pin, its settings file, the files the image reads, its writable state, and any
initial state (physical/gateway.md §1.1).

-   **A service is declared by its own type**, which states what its image
    needs of its machine and holds the census entry it stands for rather than
    naming it, so a resolver bound to a service with no address cannot be
    written.
-   **In-container paths are the image's**: a declaration decides only which
    file or directory of the device is bound onto them.
-   **The images run s6-overlay, not systemd**: a container is told things
    through its PID 1's environment, is stopped with `SIGKILL`, and refuses an
    environment carrying `S6_CMD_RECEIVE_SIGNALS` (physical/gateway.md §1).
-   **Host networking is the absence of a bridge**: only a declaration built
    on a bridged census entry has one, so the overlay daemon, which must share
    the host's network namespace, cannot acquire one (physical/gateway.md §1).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from types import MappingProxyType
from typing import Annotated, final

import pulumi

from kluster import conventions
from kluster.components.gateway import nspawn
from kluster.components.gateway.nspawn import NspawnRuntime
from kluster.components.gateway.persistence import TEMPLATE_PACKAGE
from kluster.lib import templates
from kluster.lib.secret import Secret
from kluster.lib.versions import ImagePin
from kluster.providers.device_files.provider import Connection, DeviceArtifact, DeviceFile
from putils import Component

__all__ = (
    'ADGUARD_INSTALL',
    'ADGUARD_STATE',
    'CADDY_CONFIG',
    'CADDY_CONFIG_HOME',
    'CADDY_RESOLV_CONF',
    'CADDY_STATE',
    'CADDY_TOKEN_PATH',
    'CAPABILITY',
    'CONFIG_MODE',
    'CONTAINER_BRIDGE',
    'ENV_IPV4_CIDR',
    'ENV_IPV4_GATEWAY',
    'ENV_IPV6_TOKEN',
    'KILL_SIGNAL',
    'OVERLAY_DAEMON_CONF',
    'OVERLAY_DAEMON_SETTINGS',
    'OVERLAY_NETWORKS',
    'OVERLAY_SETTINGS',
    'OVERLAY_STATE',
    'S6_CMD_RECEIVE_SIGNALS',
    'S6_KILL_GRACETIME',
    'SECRET_MODE',
    'SONY_SOURCE_HOST',
    'SONY_SOURCE_URI',
    'TUN_DEVICE',
    'BridgedDeclaration',
    'CaddyService',
    'Container',
    'ContainerDeclaration',
    'InitialState',
    'MountedFile',
    'OverlayDaemon',
    'ResolverService',
    'ServiceDeclaration',
    'caddyfile',
    'mounted_path',
    'net_setup_environment',
    'nspawn_file',
    'overlay_daemon_conf',
    'overlay_settings',
    'resolv_conf',
)

CONFIG_MODE = '0644'
SECRET_MODE = '0600'

# ---------------------------------------------------------------------------
# What the images are
# ---------------------------------------------------------------------------

#: The resolver's working directory, which the image starts it against
#: (`-w /data/adguard -c /data/adguard/AdGuardHome.yaml`) and which is bound
#: from the device, so a digest bump replaces the installation at
#: `ADGUARD_INSTALL` and keeps the configuration (`ResolverService`).
ADGUARD_STATE = '/data/adguard'
ADGUARD_INSTALL = '/opt/AdGuardHome'

#: Where caddy reads its configuration and keeps the certificates and account
#: keys it must not lose: the image names both through `XDG_CONFIG_HOME` and
#: `XDG_DATA_HOME`, so setting them decides which file is read and which
#: directory, bound from the device, outlives a rootfs bump. `/etc` as the
#: config home puts the `Caddyfile` at `/etc/caddy/Caddyfile`, beside the token
#: it reads.
CADDY_CONFIG_HOME = '/etc'
CADDY_STATE = '/var/lib/caddy'
CADDY_CONFIG = f'{CADDY_CONFIG_HOME}/caddy/Caddyfile'

#: Where caddy reads the zone-scoped token it answers DNS-01 challenges with.
#: A device secret of its own, read by nothing else on the box.
CADDY_TOKEN_PATH = '/etc/caddy/cloudflare.token'

#: Where the image's resolver library reads which resolver to ask, a site fact
#: delivered as a mounted file (physical/gateway.md §1).
CADDY_RESOLV_CONF = '/etc/resolv.conf'

#: Where the proxy fetches Sony's names from: the `sony` category of
#: v2fly/domain-list-community as MetaCubeX/meta-rules-dat rebuilds it daily, one
#: `+.<name>` a line, asked of GitHub's API, which answers with the file in
#: base64 inside JSON (physical/gateway.md §1.7).
SONY_SOURCE_HOST = 'api.github.com'
SONY_SOURCE_URI = '/repos/MetaCubeX/meta-rules-dat/contents/geo/geosite/sony.list?ref=meta'

#: The device node the overlay daemon needs, and the state directory whose
#: contents are its identity on the overlay and the networks it joins: the
#: directory the image's run script starts the daemon against
#: (`zerotier-one /var/lib/zerotier-one`), so it moves only with the image.
TUN_DEVICE = '/dev/net/tun'
OVERLAY_STATE = '/var/lib/zerotier-one'

#: The directory under `OVERLAY_STATE` that holds one file per network the
#: daemon is a member of: `<network id>.conf`, which it joins at start and
#: rewrites with what its controller sends, and `<network id>.local.conf`,
#: the member's own settings for that network, which it reads when the
#: network comes up. Both names are the daemon's
#: (`OneService.cpp` at ZeroTier 1.16.2).
OVERLAY_NETWORKS = 'networks.d'

#: The gateway's own settings on the overlay, in the daemon's names: which of
#: what the controller pushes the gateway installs, which the controller cannot
#: read or set (physical/gateway.md §2.2).
OVERLAY_SETTINGS: Mapping[str, bool] = MappingProxyType(
    {
        'allowManaged': True,
        'allowGlobal': True,
        'allowDefault': False,
        'allowDNS': False,
    }
)

#: The daemon's own settings file, at the root of `OVERLAY_STATE`: the name
#: and the place the daemon reads it from at start (`OneService.cpp` at
#: ZeroTier 1.16.2).
OVERLAY_DAEMON_CONF = 'local.conf'

#: The gateway's daemon settings, in the daemon's names, read at start (the
#: `local.conf` section of the daemon's `service/README.md`, and its
#: `OneService.cpp` at 1.16.2). They pin it to one UDP port, the one the
#: census's WAN-local allow admits (`conventions.overlay.UDM_PORT`), with no
#: secondary port at start or after an outage, and no UPnP or NAT-PMP mapping
#: (physical/gateway.md §1). `secondaryPort` is set, which keeps the daemon
#: from binding a random port after an outage, and is never bound; it equals
#: the primary port, so even a daemon that bound it would hold no port the
#: allow does not admit.
OVERLAY_DAEMON_SETTINGS: Mapping[str, int | bool] = MappingProxyType(
    {
        'primaryPort': conventions.overlay.UDM_PORT,
        'allowSecondaryPort': False,
        'secondaryPort': conventions.overlay.UDM_PORT,
        'portMappingEnabled': False,
    }
)

#: The device bridge a service on the container VLAN attaches to. It is that
#: VLAN's bridge — the container services are what the VLAN exists for.
CONTAINER_BRIDGE = 'br5'

#: The capability every image here configures its own interface with. A
#: machine on a bridge holds it in nspawn's default set anyway; the machine in
#: the host's network namespace needs it stated.
CAPABILITY = 'CAP_NET_ADMIN'

#: How a container is stopped, outside and in: `SIGKILL`, since s6 returns from
#: a gentler signal with its supervisors still holding the machine's control
#: group (physical/gateway.md §1), and a zero grace time, so the supervision
#: tree waits on nothing on its way down.
KILL_SIGNAL = 'SIGKILL'
S6_KILL_GRACETIME = 0

#: The s6 variable a machine's environment may never carry, refused by
#: `nspawn_file`: a non-zero value takes away the `SIGINT` handler
#: `machinectl reboot` is expected to bounce a machine through
#: (physical/gateway.md §1).
S6_CMD_RECEIVE_SIGNALS = 'S6_CMD_RECEIVE_SIGNALS'

#: What an image's own network setup reads out of PID 1's environment: the
#: address with its prefix, the router, and the token that fixes the interface
#: half of the v6 address (`net_setup_environment`). The names belong to the
#: images (the AdGuard `net-setup` service), not to this program.
ENV_IPV4_CIDR = 'IPV4_CIDR'
ENV_IPV4_GATEWAY = 'IPV4_GATEWAY'
ENV_IPV6_TOKEN = 'IPV6_TOKEN'


# ---------------------------------------------------------------------------
# What a service is made of
# ---------------------------------------------------------------------------


@final
@dataclass(frozen=True)
class MountedFile:
    """A file written on the device and bind-mounted into the container.

    `target` is the path inside the container the image reads it at; the file
    itself sits in the machine's own directory. It is mounted read-only and
    is this program's on every deployment, which is what separates it from an
    initial-state file.

    `content` does not print, whatever type it is handed over as. With
    `secret` set it holds a credential the image reads.
    """

    name: str
    target: str
    content: Annotated[pulumi.Input[str], Secret] = field(repr=False, compare=False)
    secret: bool = False


@final
@dataclass(frozen=True)
class InitialState:
    """A file placed into a service's own state, once, when it has none.

    Unlike a `MountedFile` it becomes the service's the moment it is placed,
    for software that rewrites it. It is copied into the state directory only
    while that directory is empty and left alone afterwards, is not
    bind-mounted, and is outside the content stamp (physical/gateway.md §1.1).

    `content` does not print, as `MountedFile.content` does not.
    """

    #: Where it lands, relative to the service's state directory, and equally
    #: where it is delivered, relative to the machine's initial-state directory
    #: (`nspawn.initial_state_path`), so the device is told nothing else.
    into: str
    content: Annotated[pulumi.Input[str], Secret] = field(repr=False, compare=False)


@dataclass(frozen=True)
class ContainerDeclaration[S: conventions.gateway.ContainerService]:
    """One service, as the gateway declares it: its census entry and its image.

    The census entry is held rather than named, so the binding is a reference
    the type checker follows instead of a string looked up at runtime. What the
    image needs of its machine is stated by the subclass that stands for it;
    the defaults here are no writable state, no device node, nothing injected
    and nothing mounted.
    """

    service: S
    #: The image the machine boots, pinned by digest. The device receives this
    #: reference alone and pulls the image itself (physical/gateway.md §1).
    pin: ImagePin

    @property
    def state(self) -> str | None:
        """The directory inside the container bind-mounted from the device."""
        return None

    @property
    def devices(self) -> tuple[str, ...]:
        """Device nodes the container needs, bound into the machine."""
        return ()

    @property
    def environment(self) -> Mapping[str, str]:
        """What the machine's settings put into the container's PID 1."""
        return {}

    @property
    def mounted_files(self) -> tuple[MountedFile, ...]:
        return ()

    @property
    def initial_state(self) -> InitialState | None:
        return None

    @property
    def bridge(self) -> str | None:
        """The device bridge the machine attaches the container to.

        `None` is the host's own network namespace, which is what nspawn does
        when it is given no bridge at all.
        """
        return None

    @property
    def state_bind(self) -> str | None:
        """The bind the machine keeps the service's writable state through."""
        return None if self.state is None else f'{nspawn.state_path(self.service.name)}:{self.state}'

    @property
    def unit_name(self) -> str:
        """The unit that runs this service, which is systemd's own template."""
        return nspawn.machine_unit(self.service.name)


@dataclass(frozen=True)
class BridgedDeclaration(ContainerDeclaration[conventions.gateway.BridgedService]):
    """A service on the container VLAN, holding an address there.

    It is built on a bridged census entry, which is where the address comes
    from and the only way a machine names a bridge.
    """

    @property
    def bridge(self) -> str:
        return CONTAINER_BRIDGE


@final
@dataclass(frozen=True)
class CaddyService(BridgedDeclaration):
    """The gateway's reverse proxy, and its own TLS issuer (physical/gateway.md §1).

    `acme_token` is the zone-scoped device secret it answers DNS-01 challenges
    with, separate from the cluster issuer's. It does not print, whatever type
    it is handed over as.

    Its address is injected as the resolvers' is, through the image's
    `net-setup`, which the proxy is ordered after and which fails without it,
    so the proxy answers at the census's address or does not start. It reads
    its `Caddyfile` under `XDG_CONFIG_HOME`, keeps its certificates under
    `XDG_DATA_HOME`, and resolves through the gateway's own resolver, at the
    container VLAN's gateway, the address its network setup takes as the
    default route.

    `vhosts` are the services it fronts, and `legacy` the census of names it
    still serves for applications that have not migrated (§1.5). Both are the
    entries themselves rather than keys into a table, so the file this renders
    changes when the census does and at no other time.
    """

    acme_token: Annotated[pulumi.Input[str], Secret] = field(repr=False, compare=False)
    vhosts: tuple[conventions.gateway.BridgedService, ...]
    legacy: tuple[conventions.gateway.LegacyVhost, ...]

    @property
    def state(self) -> str:
        return CADDY_STATE

    @property
    def environment(self) -> Mapping[str, str]:
        return {
            'XDG_CONFIG_HOME': CADDY_CONFIG_HOME,
            'XDG_DATA_HOME': CADDY_STATE,
            'HOME': CADDY_STATE,
            **net_setup_environment(self.service.address),
        }

    @property
    def mounted_files(self) -> tuple[MountedFile, ...]:
        return (
            MountedFile(name='Caddyfile', target=CADDY_CONFIG, content=caddyfile(self)),
            MountedFile(name='cloudflare.token', target=CADDY_TOKEN_PATH, content=self.acme_token, secret=True),
            MountedFile(name='resolv.conf', target=CADDY_RESOLV_CONF, content=resolv_conf()),
        )


@final
@dataclass(frozen=True)
class ResolverService(BridgedDeclaration):
    """One AdGuard Home instance: half of the LAN's name service.

    Its address is delivered through PID 1's environment, which the image's
    `net-setup` configures the interface from before the resolver may start,
    so a resolver never comes up on an address the LAN was not told about.
    It is given no configuration and no initial state: an instance with none
    starts in first run, which the `dns` stack's setup configures
    (physical/gateway.md §1, declarative/dns.md §3).
    """

    @property
    def state(self) -> str:
        return ADGUARD_STATE

    @property
    def environment(self) -> Mapping[str, str]:
        return net_setup_environment(self.service.address)


@final
@dataclass(frozen=True)
class OverlayDaemon(ContainerDeclaration[conventions.gateway.HostNetworkService]):
    """The container that carries the overlay membership (physical/gateway.md §1).

    It runs in the host's own network namespace, which being built on the
    host-networked census entry states: no address, so no bridge. Nothing is
    injected into its environment. Its machine holds the tunnel device, the
    state bind that is its identity on the overlay, and three files in that
    state:

    -   **the network it joins**, an initial state: an empty
        `<network id>.conf` under `networks.d/`, named for
        `conventions.overlay.NETWORK_ID`, which the daemon makes its own from
        its first start;
    -   **its settings on that network**, a mounted file, the
        `<network id>.local.conf` beside it (`OVERLAY_SETTINGS`);
    -   **its own settings**, a mounted file, `local.conf` at the root of its
        state (`OVERLAY_DAEMON_SETTINGS`).

    The mounted files are bound read-only and are in the content stamp, so a
    change restarts the machine and nothing on the device rewrites them.
    """

    @property
    def state(self) -> str:
        return OVERLAY_STATE

    @property
    def devices(self) -> tuple[str, ...]:
        return (TUN_DEVICE,)

    @property
    def mounted_files(self) -> tuple[MountedFile, ...]:
        settings = f'{conventions.overlay.NETWORK_ID}.local.conf'
        return (
            MountedFile(
                name=settings, target=f'{OVERLAY_STATE}/{OVERLAY_NETWORKS}/{settings}', content=overlay_settings()
            ),
            MountedFile(
                name=OVERLAY_DAEMON_CONF, target=f'{OVERLAY_STATE}/{OVERLAY_DAEMON_CONF}', content=overlay_daemon_conf()
            ),
        )

    @property
    def initial_state(self) -> InitialState:
        # `into` is relative to the state directory, which is bind-mounted at
        # `OVERLAY_STATE` -- the directory the daemon is started against.
        return InitialState(into=f'{OVERLAY_NETWORKS}/{conventions.overlay.NETWORK_ID}.conf', content='')


#: One service's declaration, whichever image it is for. Another service is a
#: new type here and a new parameter on `Gateway`, not a key in a mapping a loop
#: may or may not look up.
ServiceDeclaration = CaddyService | ResolverService | OverlayDaemon


# ---------------------------------------------------------------------------
# Where one service's files sit
# ---------------------------------------------------------------------------


def mounted_path(service: str, mounted: MountedFile) -> str:
    """Where one file the container mounts sits, inside the machine's directory.

    Secrecy is the file's mode and the resource's own marking, not a directory
    of its own: what a reader needs to find is the whole of a machine in one
    place.
    """
    return nspawn.machine_file(service, mounted.name)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def nspawn_file(declaration: ServiceDeclaration) -> str:
    """The settings that decide what one machine is when systemd starts it.

    `systemd-nspawn@.service`, systemd's own template, reads this file, so
    there is no unit to write (physical/gateway.md §1). `S6_KILL_GRACETIME` is
    the only s6 variable set here, and a declaration whose environment carries
    `S6_CMD_RECEIVE_SIGNALS` is refused.
    """
    service = declaration.service.name
    if S6_CMD_RECEIVE_SIGNALS in declaration.environment:
        # The `SIGINT` handler the variable takes from s6 is the one `machinectl
        # reboot` is expected to bounce a machine through, and losing it would
        # not announce itself (physical/gateway.md §1).
        raise ValueError(
            f'refusing to render {service}: its environment carries {S6_CMD_RECEIVE_SIGNALS}, which '
            f"replaces s6's own SIGINT handler -- the one `machinectl reboot` is expected to bounce this machine through"
        )
    bridge = declaration.bridge
    # Every conditional part is decided here, as the thing itself or as `None`,
    # and a bind is the whole argument rather than a pair the file assembles.
    return templates.render(
        TEMPLATE_PACKAGE,
        'templates/machine.nspawn.j2',
        cluster=conventions.CLUSTER_NAME,
        name=service,
        capability=CAPABILITY,
        kill_signal=KILL_SIGNAL,
        kill_gracetime=S6_KILL_GRACETIME,
        environment=declaration.environment,
        bridge=bridge,
        host_network=bridge is None,
        state_bind=declaration.state_bind,
        devices=declaration.devices,
        binds=tuple(f'{mounted_path(service, mounted)}:{mounted.target}' for mounted in declaration.mounted_files),
    )


def net_setup_environment(address: IPv4Address) -> dict[str, str]:
    """The addressing an image's own network setup reads from PID 1's environment.

    The v4 address with the container VLAN's prefix and its gateway as the
    router, and for v6 a token, the interface identifier spelled from the v4
    address, under whatever prefix router advertisements carry. Why the
    address is configured rather than leased, and why v6 is a token, is
    physical/gateway.md §1.
    """
    return {
        ENV_IPV4_CIDR: f'{address}/{conventions.CONTAINER_VLAN.v4.prefixlen}',
        ENV_IPV4_GATEWAY: str(conventions.CONTAINER_VLAN.require_gateway()),
        ENV_IPV6_TOKEN: f'::{address}',
    }


def caddyfile(declaration: CaddyService) -> str:
    """The gateway's vhosts, each zone's under one wildcard certificate the proxy issues itself.

    -   **One site block per zone**, on the zone's wildcard and never its
        apex (item 4 of declarative/dns.md §4), matching each vhost inside it
        by host and refusing every other name. A wildcard covers one label, so
        every name served is one label under its zone, which
        `test_conventions` holds of the census.
    -   **The controller console** is proxied to the device's own leg on its
        self-signed certificate (`conventions.gateway.CONTROLLER_UPSTREAM`),
        with the client's `Host` named
        (`conventions.gateway.SelfSignedUpstream.pass_host_header`). The
        gateway's bare name, over plain HTTP alone, is redirected to the
        console's vhost.
    -   **Sony's names** are served at the proxy's own address
        (`conventions.gateway.SONY_LIST_URL`), as rules that hold for the
        PS4 alone. Only a line that is a name passes, and each is
        written with the PS4's addresses; a list that cannot be fetched,
        or lacks `playstation.net`, is an error and no list
        (physical/gateway.md §1.7).
    -   **No site block names a resolver** for the DNS-01 challenge, so the
        record is checked against the zone's authoritative servers
        (physical/gateway.md §1).
    -   **The global options** are the ACME contact, which the account in the
        state directory is loaded by, `debug`, and `admin off`
        (physical/gateway.md §1).
    -   **The retiring LAN zone's block** is rendered while its census has a
        row (physical/gateway.md §1.5).
    """
    return templates.render(
        TEMPLATE_PACKAGE,
        'templates/Caddyfile.j2',
        acme_contact=conventions.gateway.ACME_CONTACT,
        zone=conventions.ZONE_PRIMARY,
        controller=conventions.gateway.VHOST_CONTROLLER,
        controller_bare_name=conventions.gateway.CONTROLLER_BARE_NAME,
        controller_upstream=conventions.gateway.CONTROLLER_UPSTREAM,
        token_path=CADDY_TOKEN_PATH,
        api_port=conventions.gateway.ADGUARD_API_PORT,
        sony_list_address=conventions.gateway.CADDY.address,
        sony_list_path=conventions.gateway.SONY_LIST_PATH,
        sony_source_host=SONY_SOURCE_HOST,
        sony_source_uri=SONY_SOURCE_URI,
        # The addresses AdGuard Home's `$client` modifier takes, joined as it takes several.
        ps4='|'.join(str(interface.v4) for interface in conventions.PS4),
        # Both rolls as the declaration was handed them, so the file names each
        # service's own vhost and each legacy row's own upstream without a
        # second list to keep in step.
        vhosts=declaration.vhosts,
        legacy_zone=conventions.gateway.ZONE_LEGACY,
        legacy=declaration.legacy,
    )


def resolv_conf() -> str:
    """Which resolver a container asks, for a container that cannot use the image's.

    Exactly one entry, the gateway's own resolver (physical/gateway.md §1).
    """
    return templates.render(
        TEMPLATE_PACKAGE,
        'templates/resolv.conf.j2',
        cluster=conventions.CLUSTER_NAME,
        resolver=str(conventions.CONTAINER_VLAN.require_gateway()),
    )


def overlay_settings() -> str:
    """The gateway's settings on the overlay network, as its daemon reads them.

    One `name=value` line per setting, a boolean as `1` or `0`: the format the
    daemon writes the file in itself and parses with its own dictionary type.
    That format has no comment syntax, so the file carries no header naming
    who manages it.
    """
    return ''.join(f'{name}={int(value)}\n' for name, value in OVERLAY_SETTINGS.items())


def overlay_daemon_conf() -> str:
    """The gateway's daemon settings, as its daemon reads them.

    A JSON object whose `settings` member holds them: the format of the file
    the daemon parses at start, and of the one its control API writes. A
    file that does not parse stops the daemon rather than starting it on its
    defaults. JSON has no comment syntax, so the file carries no header naming
    who manages it.
    """
    return json.dumps({'settings': dict(OVERLAY_DAEMON_SETTINGS)}, indent=4) + '\n'


class Container(Component, pulumi_type='kluster:gateway:Container'):
    """One container service on the device, and every file that defines it.

    It owns its root filesystem, its settings file, the files it mounts, its
    initial state where it has one, and its unit's drop-in. Declaring it is
    what makes the machine exist and dropping it is what retires one: the
    runtime is told of a machine by its directory alone (physical/gateway.md
    §1.1). It exposes the unit that runs the machine.

    **Every file runs the runtime's hook once it lands**, which converges the
    machine and holds it to having come up (`nspawn.machine_hook`). Each file
    depends on the runtime's convergers itself, since Pulumi does not push a
    component's own `depends_on` down to its children.

    **The machine starts once, with every piece in place**: the files the
    container reads and the drop-in first, the settings file after them, since
    it names those files as binds, and the root filesystem last, whose
    delivery is the one that starts the machine.

    `after` is what this machine must be actuated behind, a constraint on the
    set of machines rather than on one (physical/gateway.md §1.1).
    """

    def __init__(
        self,
        name: str,
        *,
        declaration: ServiceDeclaration,
        runtime: NspawnRuntime,
        connection: Connection,
        after: Sequence[pulumi.Resource] = (),
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        service = declaration.service.name
        owner = conventions.gateway.SSH_USER
        child = self.child_opts(depends_on=[*runtime.convergers, *after])

        self.unit_name: str = declaration.unit_name

        self.mounted_files = {
            mounted.name: DeviceFile(
                f'{name}-file-{mounted.name}',
                connection=connection,
                path=mounted_path(service, mounted),
                content=mounted.content,
                mode=SECRET_MODE if mounted.secret else CONFIG_MODE,
                owner=owner,
                hook=runtime.hook(service, mounted_path(service, mounted)),
                secret=mounted.secret,
                opts=child,
            )
            for mounted in declaration.mounted_files
        }
        initial = declaration.initial_state
        # Under the machine's initial-state directory, which keeps it out of the
        # content stamp and tells the converger where it goes
        # (physical/gateway.md §1.1).
        self.initial_state: DeviceFile | None = (
            None
            if initial is None
            else DeviceFile(
                f'{name}-initial-state',
                connection=connection,
                path=nspawn.initial_state_path(service, initial.into),
                content=initial.content,
                mode=CONFIG_MODE,
                owner=owner,
                hook=runtime.hook(service, nspawn.initial_state_path(service, initial.into)),
                opts=child,
            )
        )
        # What the machine's unit says that its settings file cannot
        # (`nspawn.machine_dropin`). It is outside the content stamp: a drop-in
        # takes effect on the reload its own delivery does, and is no reason to
        # bounce the machine.
        self.dropin: DeviceFile = runtime.dropin(service, bridge=declaration.bridge, opts=child)

        before_the_machine_starts: list[pulumi.Resource] = [
            *self.mounted_files.values(),
            *([] if self.initial_state is None else [self.initial_state]),
            self.dropin,
        ]

        settings = nspawn.nspawn_path(service)
        self.settings = DeviceFile(
            f'{name}-nspawn',
            connection=connection,
            path=settings,
            content=nspawn_file(declaration),
            mode=CONFIG_MODE,
            owner=owner,
            hook=runtime.hook(service, settings),
            opts=self.child_opts(depends_on=[*runtime.convergers, *after, *before_the_machine_starts]),
        )
        root = nspawn.rootfs_path(service)
        self.image = DeviceArtifact(
            f'{name}-image',
            connection=connection,
            repository=declaration.pin.repository,
            tag=declaration.pin.tag,
            digest=declaration.pin.digest,
            root=root,
            # The one hook that may roll back (physical/gateway.md §1.1).
            hook=runtime.hook(service, root, rollback=True),
            opts=self.child_opts(depends_on=[*runtime.convergers, *after, *before_the_machine_starts, self.settings]),
        )

        self.register_outputs({})
