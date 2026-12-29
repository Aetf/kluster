"""The gateway's dynamic DNS service: keeps public `A` and `AAAA` records on the home's live kernel addresses.

`physical` delivers `kluster-ddns` (`ddns_program.py`), its systemd unit, its
declarative JSON configuration and its root-`0600` Cloudflare token file under
`/data/custom/` through `DevicePersistence` (physical/gateway.md §1.2, §4.2
rule 9). Both `kluster-ddns` and `gateway-health` reading 14 derive their
targets from `uplink_targets()`, so what the daemon writes and what the daily
check verifies are one table.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import final

import pulumi

from kluster import conventions
from kluster.components.gateway.persistence import (
    FILE_MODE,
    TEMPLATE_PACKAGE,
    DevicePersistence,
    executable_path,
    skeleton_path,
)
from kluster.components.gateway.prefix import WAN_INTERFACE
from kluster.lib import templates
from kluster.providers.device_files.provider import Connection, DeviceDirectory, DeviceFile
from putils import Component

__all__ = (
    'CONFIG_FILE',
    'DIRECTORY',
    'EXECUTABLE',
    'PROGRAM_MODULE',
    'RESTART_DELAY',
    'SECRET_MODE',
    'TOKEN_FILE',
    'UNIT',
    'DynamicDns',
    'UplinkTarget',
    'config_json',
    'config_path',
    'executable_script',
    'restart_hook',
    'token_path',
    'unit_file',
    'uplink_targets',
)

#: The directory under `/data/custom` that holds `kluster-ddns`'s config and
#: root-`0600` token file.
DIRECTORY = 'ddns'

#: The standalone executable under `/data/custom/bin`, its Python source module
#: beside this file, and the systemd unit under `/data/custom/units`.
EXECUTABLE = 'kluster-ddns'
PROGRAM_MODULE = 'ddns_program.py'
UNIT = 'kluster-ddns.service'

#: The two files delivered under `/data/custom/ddns`: declarative non-secret
#: JSON configuration and the root-`0600` Cloudflare API token.
CONFIG_FILE = 'config.json'
TOKEN_FILE = 'cloudflare.token'

#: Permission mode for the Cloudflare token file on the gateway.
SECRET_MODE = '0600'

#: Seconds systemd waits before restarting `kluster-ddns.service` on exit.
RESTART_DELAY = 10


@final
@dataclass(frozen=True)
class UplinkTarget:
    """One public home name whose `A` and `AAAA` records the gateway maintains."""

    name: str
    #: The bridge on the gateway carrying the `/64` under which the host forms its SLAAC EUI-64 GUA.
    bridge: str
    #: The host interface's MAC address, whose modified EUI-64 completes the bridge's `/64`.
    mac: str


def uplink_targets(bridges: Mapping[conventions.SiteNetwork, str]) -> tuple[UplinkTarget, ...]:
    """Every public home name the gateway keeps, with the bridge and MAC its `AAAA` derives from.

    Single source of truth for `kluster-ddns` and `gateway-health` reading 14:
    the home site's front (`FRONT_HOME`, on `CLUSTER_VLAN` with
    `HOMELAB_NODE_MAC`) and each `internet_ssh` host in `conventions.hosts.HOSTS`.
    Every target must lie in `conventions.ZONE_SHORT` (the zone
    `gatewayDyndnsToken` edits) and on a network present in `bridges`.
    """
    if conventions.CLUSTER_VLAN not in bridges:
        raise ValueError(f'bridges lacks the cluster network ({conventions.CLUSTER_VLAN.name})')
    targets = [
        UplinkTarget(
            name=conventions.FRONT_HOME.name,
            bridge=bridges[conventions.CLUSTER_VLAN],
            mac=conventions.HOMELAB_NODE_MAC,
        )
    ]
    for host, _ in conventions.hosts.ssh_entries():
        if host.at.network not in bridges:
            raise ValueError(
                f'host {host.label!r} sits on {host.at.network.name}, which has no bridge in NETWORK_BRIDGES'
            )
        targets.append(UplinkTarget(name=host.name, bridge=bridges[host.at.network], mac=host.at.mac))
    zone_suffix = f'.{conventions.ZONE_SHORT}'
    for target in targets:
        if not target.name.endswith(zone_suffix):
            raise ValueError(f'{target.name!r} is outside {conventions.ZONE_SHORT!r}, the zone the gateway token edits')
    return tuple(targets)


def config_path() -> str:
    """Where `kluster-ddns`'s declarative JSON configuration sits on the device."""
    return f'{skeleton_path(DIRECTORY)}/{CONFIG_FILE}'


def token_path() -> str:
    """Where `kluster-ddns`'s root-`0600` Cloudflare API token sits on the device."""
    return f'{skeleton_path(DIRECTORY)}/{TOKEN_FILE}'


def restart_hook() -> str:
    """Restart `kluster-ddns.service` when active, printing nothing of any file it delivers.

    Runs after create, update and delete of the executable, config and token
    files: on first install the unit is not active yet so this is a no-op, on
    an update it reloads the running daemon onto the new bytes, and on destroy
    the unit has already been stopped before its files are removed.
    """
    unit = shlex.quote(UNIT)
    return f'if systemctl is-active --quiet {unit}; then systemctl restart {unit}; fi'


def config_json(targets: Sequence[UplinkTarget], *, wan: str = WAN_INTERFACE) -> str:
    """Render `kluster-ddns`'s declarative non-secret JSON configuration."""
    payload = {
        'zone': conventions.ZONE_SHORT,
        'wan_interface': wan,
        'ttl': conventions.ANCHOR_TTL,
        'targets': [{'name': target.name, 'bridge': target.bridge, 'mac': target.mac} for target in targets],
    }
    return json.dumps(payload, indent=2) + '\n'


def executable_script() -> str:
    """The standalone Python 3 stdlib executable delivered to `/data/custom/bin/kluster-ddns`."""
    return templates.load(TEMPLATE_PACKAGE, PROGRAM_MODULE)


def unit_file() -> str:
    """The systemd service unit that keeps `kluster-ddns` running on the gateway."""
    return templates.render(
        TEMPLATE_PACKAGE,
        f'templates/{UNIT}.j2',
        cluster=conventions.CLUSTER_NAME,
        executable=executable_path(EXECUTABLE),
        config=config_path(),
        token=token_path(),
        restart_delay=RESTART_DELAY,
    )


class DynamicDns(Component, pulumi_type='kluster:gateway:DynamicDns'):
    """The gateway's dynamic DNS daemon, its config, its secret token file, and its systemd unit."""

    def __init__(
        self,
        name: str,
        *,
        connection: Connection,
        mechanism: DevicePersistence,
        targets: Sequence[UplinkTarget],
        token: pulumi.Input[str],
        wan: str = WAN_INTERFACE,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        if not targets:
            raise ValueError('DynamicDns needs at least one target to reconcile')
        super().__init__(name, opts=opts)

        hook = restart_hook()
        self.directory: DeviceDirectory = mechanism.skeleton_dir(DIRECTORY, opts=self.child_opts())
        self.executable: DeviceFile = mechanism.executable(
            EXECUTABLE, executable_script(), hook=hook, opts=self.child_opts()
        )
        after_dir = self.child_opts(depends_on=[self.directory])
        self.config: DeviceFile = DeviceFile(
            f'{name}-config',
            connection=connection,
            path=config_path(),
            content=config_json(targets, wan=wan),
            mode=FILE_MODE,
            owner=conventions.gateway.SSH_USER,
            hook=hook,
            opts=after_dir,
        )
        self.token: DeviceFile = DeviceFile(
            f'{name}-token',
            connection=connection,
            path=token_path(),
            content=pulumi.Output.secret(pulumi.Output.from_input(token).apply(lambda value: f'{value.strip()}\n')),
            mode=SECRET_MODE,
            owner=conventions.gateway.SSH_USER,
            hook=hook,
            secret=True,
            opts=after_dir,
        )
        # The unit starts the daemon on installation, so executable, config and
        # token must all be on disk before the unit lands.
        self.unit: DeviceFile = mechanism.unit(
            UNIT,
            unit_file(),
            opts=self.child_opts(depends_on=[self.executable, self.config, self.token]),
        )

        self.register_outputs({})
