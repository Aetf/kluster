"""`gateway-health`, run against a stand-in device: what it reads, what it reports, and that it writes nothing.

The executable is rendered from the declarations the stack program builds the
gateway out of, and run as the homelab host runs it: no argument for the
reading, `--certificates` for the list a LAN probe works from. Its systemd is
`tests/fake_systemd.py`, behind a `systemctl` that answers `--version` itself
with the release a case sets. `dpkg-query`, which answers for the `dash`
package with the version a case sets, `machinectl`, which names a running machine's
leader, `nsenter`, which runs `zerotier-cli info` in the overlay member's
leader's mount namespace and `ip -o link show host0` in a bridged machine's
leader's network namespace, the package script, whose `--check` the reading
relays, `ip`, which lists the policy rules, the device's links and a bridge's
global addresses,
`vtysh`, which answers for the routing session's peer with what the BGP daemon
was recorded answering, `curl`, which asks the proxy for the list of Sony's names, and `runuser`, which runs `psql` on the controller's
database and answers the query for the networks that opt in to UPnP with the
networks a case sets, are
stand-ins that answer what a case sets and record what they were asked.
`networkctl` and `systemd-analyze` are the stand-in systemd's own: the links it
reports are the ones a case set, and the configuration it assembles is the
files under the stand-in's tree. The base is read under that tree too: its
`/etc/debian_version` and its `/bin/sh` are files there, and so are the PD
lease, the kernel's log, and the console's record of its last check for a
release with the installed release beside it. `date` is the host's, except that the time it
gives for now is the one a case sets, so a case's window is fixed against the
recorded log it reads. `zstd`, which reads the kernel's log and writes a
rotated file as the device's rotation does, is the one `mise.toml` pins, at
the release the gateway runs.

What it reads it reads against the declaration, so the wiring of the
declaration into the program -- which machines, which units -- is
`test_gateway`'s, which renders it through the component under the mock
monitor; here the program is rendered from the same declarations directly.
"""

from __future__ import annotations

import bz2
import json
import os
import re
import textwrap
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from ipaddress import IPv6Address, IPv6Network
from pathlib import Path
from zoneinfo import ZoneInfo

import device_shell
import invented_hosts
import pinned_tools
import process_sessions
import pytest
from fake_systemd import NETWORKCTL, SYSTEMD_ANALYZE, FakeSystemd
from gateway_services import caddy, pin

from kluster import conventions
from kluster.components import gateway
from kluster.components.gateway import container, ddns, nspawn, persistence
from kluster.components.gateway.prefix import WAN_INTERFACE
from kluster.providers import pd_lease

#: What the BGP daemon answers `vtysh -c 'show bgp neighbors <peer> json'` with for
#: the session's peer, as the gateway answered it with the controller's
#: configuration applied and the worker not yet peering: the session `Idle`.
NEIGHBOR = (Path(__file__).parent / 'data' / 'frr-neighbor-idle.json').read_text()

#: The peer the recorded answer is for, which is the session's.
PEER = conventions.HOMELAB_NODE_IPV4

#: What `vtysh` prints, on stderr, and its exit status, where no daemon of the
#: suite runs: as the gateway answered with no BGP configuration on the site.
NO_SUITE = 'Exiting: failed to connect to any daemons.'

#: What the BGP daemon answers for a neighbor it does not hold. Not read off
#: the gateway: FRR's own answer, `bgp_show_neighbor` in `bgpd/bgp_vty.c` of
#: FRR 10.1, the release the firmware ships, which adds `bgpNoSuchNeighbor`
#: to the answer when no peer matches.
NO_SUCH_NEIGHBOR = '{\n  "bgpNoSuchNeighbor":true\n}\n'

#: What the controller's database answers for the networks that opt in to UPnP
#: with the server LAN opted in alone: its subnet as the controller spells it
#: and its name, from the server LAN's network object as it was read off the
#: controller's database.
SERVER_LAN_OPTED_IN = '192.168.80.1/24\tDefault\n'

#: The IoT VLAN's network object, opted in beside it.
IOT_OPTED_IN = '192.168.90.1/24\tIoT\n'

#: The playbook section every finding points into.
PLAYBOOK_DOC = Path(__file__).parent.parent / 'docs' / 'physical' / 'gateway.md'

#: One finding, as the executable prints it.
FINDING = re.compile(r'^(?P<subject>[^:]+): (?P<state>.+) — playbook: physical/gateway\.md §3, "(?P<title>[^"]+)"$')

#: What `zerotier-cli info` prints for a member that reached its roots, for one that reached
#: them only over the TCP relay, and for one that did not.
ONLINE = '200 info 0123456789 1.14.2 ONLINE'
TUNNELED = '200 info 0123456789 1.14.2 TUNNELED'
OFFLINE = '200 info 0123456789 1.14.2 OFFLINE'

RESOLVERS = tuple(
    container.ResolverService(service=resolver, pin=pin(resolver.name)) for resolver in conventions.gateway.RESOLVERS
)
OVERLAY = container.OverlayDaemon(service=conventions.gateway.OVERLAY, pin=pin(conventions.gateway.OVERLAY.name))
#: The process id the stand-in `machinectl` gives each running machine's leader.
LEADERS = {
    declaration.service.name: str(4242 + offset) for offset, declaration in enumerate((caddy(), *RESOLVERS, OVERLAY))
}
#: The machines on a bridge, as the declaration names them, and the bridge each attaches to.
BRIDGED = {declaration.service.name: declaration.bridge for declaration in (caddy(), *RESOLVERS)}

#: Where under the device the stand-in systemd keeps its own records.
SYSTEMD = 'systemd'

MACHINE_UNITS = tuple(declaration.unit_name for declaration in (caddy(), *RESOLVERS, OVERLAY))

#: The address families the device holds policy rules in, as `ip -<family>` names them.
RULE_FAMILIES = ('4', '6')

#: The policy rules of a healthy gateway, in either family, in the form
#: `ip rule show` prints them: the firmware's rule that looks up the main
#: table, and no kernel-default `32766` one that looks up main, which the
#: device does not hold.
RULES = '0:\tfrom all lookup local\n32000:\tfrom all lookup main\n'
#: The same rules after networkd removed what it did not create, which leaves
#: the kernel's own.
RULES_WITHOUT_MAIN = '0:\tfrom all lookup local\n'

#: A port one of the machines attaches with, as nspawn names it.
PORT = 'vb-caddy'

#: The longest name a network interface may have (IFNAMSIZ less its terminator).
IFNAME_MAX = 15

#: The lease the read last reported: the gateway's, recorded with its prefix
#: rewritten under the documentation prefix.
RECORDED_LEASE = (Path(__file__).parent / 'data' / 'pd.leases').read_text()

#: Each declared network's bridge, and the /64 that read gave it.
_RECORDED_SUBNETS = pd_lease.parse(RECORDED_LEASE, WAN_INTERFACE).subnets
DELEGATED: dict[str, IPv6Network] = {bridge: _RECORDED_SUBNETS[bridge] for bridge in gateway.NETWORK_BRIDGES.values()}

#: The cluster network's bridge.
BRIDGE = gateway.NETWORK_BRIDGES[conventions.CLUSTER_VLAN]

#: The names whose records `kluster-ddns` keeps, as a client away from home asks
#: for them, and the cluster-VLAN uplink host target among them.
with invented_hosts.standing_in():
    UPLINKS = ddns.uplink_targets(gateway.NETWORK_BRIDGES)
CLUSTER_UPLINK = next(target for target in UPLINKS if target.bridge == BRIDGE)
FRONT = CLUSTER_UPLINK.name
PUBLIC_NAMES = tuple(target.name for target in UPLINKS)
FORMER_V6 = '2001:db8:83:1719::5054:ff:fe07:a'


def _expected_v6(target: ddns.UplinkTarget, subnets: Mapping[str, IPv6Network] = DELEGATED) -> str:
    return str(conventions.eui64_address(subnets[target.bridge], target.mac))


#: The kernel's log across a day of the WAN port losing carrier, as the
#: gateway's `/var/log/kern.log` held it: each loss a `link down`, and the
#: driver's two lines when the carrier came back. The first loss is the
#: earliest of the day, at 07:30:09Z.
LOSSES = (
    '2026-12-02T23:30:09-08:00 DMSE kernel: r8125: eth8: link down\n'
    '2026-12-02T23:30:13-08:00 DMSE kernel: r8125 0001:01:00.0 eth8: Using TX_DMA_BURST[7]\n'
    '2026-12-02T23:30:13-08:00 DMSE kernel: r8125: eth8: link up\n'
    '2026-12-03T03:29:23-08:00 DMSE kernel: r8125: eth8: link down\n'
    '2026-12-03T03:30:20-08:00 DMSE kernel: r8125 0001:01:00.0 eth8: Using TX_DMA_BURST[7]\n'
    '2026-12-03T03:30:20-08:00 DMSE kernel: r8125: eth8: link up\n'
    '2026-12-03T03:32:01-08:00 DMSE kernel: r8125: eth8: link down\n'
    '2026-12-03T03:32:05-08:00 DMSE kernel: r8125 0001:01:00.0 eth8: Using TX_DMA_BURST[7]\n'
    '2026-12-03T03:32:05-08:00 DMSE kernel: r8125: eth8: link up\n'
    '2026-12-03T03:32:21-08:00 DMSE kernel: r8125: eth8: link down\n'
    '2026-12-03T03:32:39-08:00 DMSE kernel: r8125 0001:01:00.0 eth8: Using TX_DMA_BURST[7]\n'
    '2026-12-03T03:32:39-08:00 DMSE kernel: r8125: eth8: link up\n'
    '2026-12-03T03:32:43-08:00 DMSE kernel: r8125: eth8: link down\n'
    '2026-12-03T03:32:51-08:00 DMSE kernel: r8125 0001:01:00.0 eth8: Using TX_DMA_BURST[7]\n'
    '2026-12-03T03:32:51-08:00 DMSE kernel: r8125: eth8: link up\n'
    '2026-12-03T10:44:37-08:00 DMSE kernel: r8125: eth8: link down\n'
    '2026-12-03T10:44:41-08:00 DMSE kernel: r8125 0001:01:00.0 eth8: Using TX_DMA_BURST[7]\n'
    '2026-12-03T10:44:41-08:00 DMSE kernel: r8125: eth8: link up\n'
    '2026-12-03T12:44:55-08:00 DMSE kernel: r8125: eth8: link down\n'
    '2026-12-03T12:44:59-08:00 DMSE kernel: r8125 0001:01:00.0 eth8: Using TX_DMA_BURST[7]\n'
    '2026-12-03T12:44:59-08:00 DMSE kernel: r8125: eth8: link up\n'
)

#: The same day with the port holding its carrier: what the driver logs of a
#: link that comes up, and nothing of one going down.
CLEAN = ''.join(line for line in LOSSES.splitlines(keepends=True) if not line.endswith(' link down\n'))

#: The address the WAN port leases, and one it held before: documentation ones.
WAN_ADDRESS = '203.0.113.7'
FORMER_ADDRESS = '203.0.113.9'

#: The zone the device's clock is set to, whose offset its kernel's log gives.
DEVICE_ZONE = 'America/Los_Angeles'

#: When the daily run reads the log: its window starts between the first loss
#: and the second, so the first falls outside it and every other one inside.
MORNING = datetime(2026, 12, 3, 8, 0, tzinfo=UTC) + gateway.CARRIER_WINDOW

#: The release of UniFi OS the device runs, as `/usr/lib/version` spells it,
#: and the one before it, each with the vendor's name for it: the two the
#: gateway has run on this base.
RELEASE = ('v6.0.19+7ffc2e2', 'UDMPROSE.al324.v6.0.19.7ffc2e2.261119.2229')
RELEASE_BEFORE = ('v6.0.17+7bcad58', 'UDMPROSE.al324.v6.0.17.7bcad58.261103.1126')

#: What stands in for the token the console keeps in its record.
TOKEN = 'stand-in-for-the-consoles-token'

#: When the console last fetched its record, some hours before the daily run.
FETCHED = MORNING - timedelta(hours=10)


def _milliseconds(at: datetime) -> str:
    return str(int(at.timestamp()) * 1000)


#: One release as the console's record describes it, in the shape the record
#: was read off the gateway in, each value no reading takes replaced by a
#: stand-in: strings folded over two lines, a list of mappings, and the two
#: spellings of the release.
_RELEASE_RECORD = f"""\
channel: release
created: '2026-11-19T22:29:00Z'
file_size: 1000000000
id: 00000000-0000-0000-0000-000000000000
platform: UDMPROSE
product: unifi-dream
updated: '2026-11-26T00:00:00Z'
tags:
  ubnt_version: {RELEASE[1]}
version: {RELEASE[0]}
version_major: 6
version_minor: 0
version_patch: 19
version_build: 7ffc2e2
_links:
  self:
    href: >-
      https://example.com/a-link-long-enough
      that-it-is-folded
  upload:
    - name: data
      href: >-
        https://example.com/another-link
        that-is-folded
    - name: signature
      href: >-
        https://example.com/a-third-link
        that-is-folded
cachedAt: {_milliseconds(FETCHED)}
timestamp: {_milliseconds(FETCHED)}
"""

#: The console's record while it offers the installed release, which is nothing.
FIRMWARE_RECORD = f"""\
latest:
{textwrap.indent(_RELEASE_RECORD, '  ')}\
latestByChannel:
  release:
{textwrap.indent(_RELEASE_RECORD, '    ')}\
progress:
  state: idle
  url: >-
    https://example.com/a-download
    that-is-folded
  progress: 0
  bytes: 0
token: {TOKEN}
channels:
  - release
releaseChannel: release
update:
  state: idle
  failedReason: null
updatedFrom: {RELEASE_BEFORE[0]}
autoUpdate:
  schedule: null
  includeApplications: false
  preferencesPrompt: null
lastUpdateContext: null
schedule: null
updateBlockedReason: null
"""


def _renumbered(lease: str, subnets: Mapping[str, IPv6Network]) -> str:
    """`lease` with each line for one of `subnets`' bridges naming that bridge's /64 instead, as the gateway writes it."""
    lines: list[str] = []
    for line in lease.splitlines():
        fields = line.split(' ')
        if fields[1] in subnets:
            fields[3] = str(subnets[fields[1]])
        lines.append(' '.join(fields))
    return ''.join(f'{line}\n' for line in lines)


#: The lease while every declared network holds the /64 the read gave it.
LEASE = _renumbered(RECORDED_LEASE, DELEGATED)


def _addresses(bridge: str, *held: str) -> str:
    """What `ip -6 -o addr show dev <bridge> scope global` prints for addresses `held`, one line each, as UBIOS holds them."""
    return ''.join(
        f'9: {bridge}    inet6 {address} scope global dynamic noprefixroute \\       '
        'valid_lft 86313sec preferred_lft 14313sec\n'
        for address in held
    )


def _gateway_address(subnet: IPv6Network) -> IPv6Address:
    """The gateway's own first address (`::1`) on `subnet`."""
    return subnet.network_address + 1


def _holding(bridge: str, subnet: IPv6Network) -> str:
    """A bridge's global addresses while it holds `subnet`: the gateway's address there, beside its ULA."""
    return _addresses(bridge, f'{_gateway_address(subnet)}/{subnet.prefixlen}', 'fd1a:665f:8bcb:70::1/64')


def _leasing(address: str) -> str:
    """What `ip -4 -o addr show` prints of the WAN port holding `address`."""
    return (
        f'25: {WAN_INTERFACE}    inet {address}/21 brd 203.0.119.255 scope global dynamic {WAN_INTERFACE}'
        '\\       valid_lft 300000sec preferred_lft 300000sec\n'
    )


def _answered(*addresses: str, rtype: str = 'A', status: str = 'NOERROR', name: str = FRONT) -> str:
    """What `dig +noall +comments +answer` prints of a name's `A` or `AAAA`: the resolver's status, and a row per address."""
    rows = ''.join(f'{name}.\t300\tIN\t{rtype}\t{address}\n' for address in addresses)
    return (
        f';; Got answer:\n;; ->>HEADER<<- opcode: QUERY, status: {status}, id: 17734\n'
        f';; flags: qr rd ra; QUERY: 1, ANSWER: {len(addresses)}, AUTHORITY: 0, ADDITIONAL: 1\n\n'
        ';; OPT PSEUDOSECTION:\n; EDNS: version: 0, flags:; udp: 1232\n'
        + (f';; ANSWER SECTION:\n{rows}\n' if rows else '')
    )


def port_name(machine: str) -> str:
    """The host end of a bridged machine's pair, named the way nspawn names it.

    `vb-` and the machine's name, and where that is longer than an interface
    name may be, shortened with a hash of the whole in its last characters
    (systemd.net-naming-scheme(7), `v245`). The hash here is a fixed stand-in:
    the reading never derives the name, so its exact value is nobody's to match.
    """
    name = f'vb-{machine}'
    return name if len(name) <= IFNAME_MAX else f'{name[: IFNAME_MAX - 4]}a1b2'


@dataclass
class _Port:
    """The host end of a bridged machine's pair: its link index on the device, its name, and its master."""

    index: int
    name: str
    master: str | None
    #: Whether the device lists the port among its links; the machine's `host0` names it either way.
    listed: bool = True


def playbook_titles() -> set[str]:
    """The bullet titles of gateway.md §3, which is where every playbook a finding names lives."""
    text = PLAYBOOK_DOC.read_text()
    section = text[text.index('\n## 3. ') : text.index('\n## 4. ')]
    return set(re.findall(r'^-   \*\*(.+?)\*\* — trigger', section, re.MULTILINE))


@dataclass
class _Device:
    """A stand-in device, the executable rendered for it, and the logs of what its stand-ins were asked."""

    root: Path
    systemd: FakeSystemd
    #: Where the stand-ins that go ahead of the stand-in systemd's own tools live.
    tools: Path
    program: Path
    #: What the overlay member's `zerotier-cli info` prints.
    member: Path
    #: What `10-packages.sh --check` prints; absent, the check passes.
    check_fails: Path
    #: The release `systemctl --version` names.
    systemd_release: Path
    #: The version `dpkg-query` gives for the `dash` package; absent, it knows no such package.
    dash_version: Path
    #: The line `python3 --version` prints; absent, `python3` is not installed.
    python_version: Path
    #: What `ip -<family> rule show` prints, one file per family.
    rules: Path
    #: The directories networkd's configuration is assembled from, most specific first.
    etc_networkd: Path
    #: The host end of each bridged machine's pair, by machine name.
    ports: dict[str, _Port]
    #: What `ip -o link show` prints on the device.
    links: Path
    #: Present, `ip -o link show` on the device fails with what it holds.
    links_fail: Path
    #: What `ip -6 -o addr show dev <bridge> scope global` prints, one file per
    #: bridge; a bridge with no file is one the device does not have.
    addresses: Path
    #: What `ip -4 -o addr show dev eth8 scope global` prints.
    leased: Path
    #: What `dig` prints of each public name's `A` record (`_answered`), one file
    #: per name, and, where present, the status it exits with after that.
    published: Path
    dig_status: Path
    #: Present, what `curl` says of the list of Sony's names as it fails.
    sony_list_fails: Path
    #: The PD lease, where the device keeps it under the stand-in's tree.
    leases: Path
    #: The kernel's log, where the device keeps it under the stand-in's tree;
    #: a file rotated out of it is beside it, with a suffix appended.
    kernel_log: Path
    #: The console's record of its last check for a release, and the installed
    #: release, where the device keeps each under the stand-in's tree.
    firmware_record: Path
    firmware_installed: Path
    #: The time `date +%s` gives for now, in seconds since the epoch.
    now: Path
    #: What `ip -o link show host0` prints in each leader's network namespace, one file per leader, and
    #: beside each a `<leader>.warn` it writes to stderr first, where a case sets one.
    netns: Path
    #: Machines the stand-in `machinectl` no longer knows, though their units still read active: a
    #: machine that stopped between the two questions, one file per machine.
    gone: Path
    machinectl_calls: Path
    nsenter_calls: Path
    check_calls: Path
    ip_calls: Path
    #: What `vtysh` answers on stdout, and, where present, the file that makes it
    #: fail instead: its stderr, and its exit status beside it in `<file>.status`.
    neighbor: Path
    vtysh_fails: Path
    vtysh_calls: Path
    #: What `psql` answers for the networks that opt in to UPnP; where
    #: present, what it writes to stderr first, whether it then answers or
    #: fails; and, where present, the file
    #: that makes it fail instead: its output, and its exit status beside it
    #: in `<file>.status`.
    upnp: Path
    psql_warns: Path
    psql_fails: Path
    psql_calls: Path


def _stub(path: Path, body: str) -> None:
    _ = path.write_text(f'#!/bin/sh\n{body}')
    path.chmod(0o755)


def _systemd_release(*, terminate_signals_nspawn: bool) -> int:
    """A systemd release on the given side of the one `machinectl terminate` changes at, next to it."""
    return gateway.SYSTEMD_TERMINATE_RELEASE - (0 if terminate_signals_nspawn else 1)


def _link_bin_sh(root: Path, target: str) -> None:
    """The stand-in's `/bin/sh` made a link to `target`, an absolute path on the device, as Debian links it."""
    link = root / 'bin' / 'sh'
    shell = root / target.lstrip('/')
    shell.parent.mkdir(parents=True, exist_ok=True)
    link.unlink(missing_ok=True)
    link.symlink_to(os.path.relpath(shell, link.parent))


def _write_ports(device: _Device) -> None:
    """The device's links and each bridged machine's end of its pair, as `ip -o link show` prints them.

    The device's own links come first, the firmware's bridges among them; each
    port follows with its master, if it has one, and each machine's `host0`
    names its port's index as its peer.
    """
    lines = [
        '1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000'
        '\\    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00',
        *(
            f'{index}: {bridge}: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT '
            f'group default qlen 1000\\    link/ether 02:00:00:00:00:0{index} brd ff:ff:ff:ff:ff:ff'
            for index, bridge in enumerate(sorted({'br0', *BRIDGED.values()}), start=2)
        ),
    ]
    for machine, port in device.ports.items():
        master = '' if port.master is None else f'master {port.master} '
        if port.listed:
            lines.append(
                f'{port.index}: {port.name}@if2: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue {master}'
                f'state UP mode DEFAULT group default qlen 1000\\    link/ether 02:00:00:00:01:{port.index:02x} '
                'brd ff:ff:ff:ff:ff:ff link-netnsid 0'
            )
        _ = (device.netns / LEADERS[machine]).write_text(
            f'2: host0@if{port.index}: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode '
            'DEFAULT group default qlen 1000\\    link/ether 02:00:00:00:02:00 brd ff:ff:ff:ff:ff:ff '
            'link-netnsid 0\n'
        )
    _ = device.links.write_text(''.join(f'{line}\n' for line in lines))


def _device(tmp_path: Path, *, legacy: tuple[conventions.gateway.LegacyVhost, ...] | None = None) -> _Device:
    """A device every declared machine and unit is healthy on, on the declared base, before a case breaks one thing."""
    root = tmp_path.resolve() / 'device'
    logs = tmp_path / 'logs'
    tools = tmp_path / 'tools'
    live = root / 'etc-systemd-system'
    etc_networkd = root / 'etc' / 'systemd' / 'networkd.conf.d'
    for directory in (
        root,
        logs,
        tools,
        live,
        root / 'etc',
        root / 'bin',
        root / 'rules',
        root / 'netns',
        root / 'gone',
        root / 'addresses',
        root / 'published',
        root / pd_lease.LEASES.lstrip('/').rpartition('/')[0],
        root / gateway.KERNEL_LOG.lstrip('/').rpartition('/')[0],
        root / gateway.FIRMWARE_RECORD.lstrip('/').rpartition('/')[0],
        root / gateway.FIRMWARE_INSTALLED.lstrip('/').rpartition('/')[0],
        etc_networkd,
    ):
        directory.mkdir(parents=True)
    systemd = FakeSystemd(
        root / SYSTEMD, unit_path=(live,), config_path=(root / 'etc', root / 'run', root / 'usr' / 'lib')
    )
    device = _Device(
        root=root,
        systemd=systemd,
        tools=tools,
        program=root / gateway.HEALTH_PROGRAM,
        member=root / 'member-info',
        check_fails=root / 'check-fails',
        systemd_release=root / 'systemd-release',
        dash_version=root / 'dash-version',
        python_version=root / 'python-version',
        rules=root / 'rules',
        etc_networkd=etc_networkd,
        ports={
            machine: _Port(index=10 + offset, name=port_name(machine), master=bridge)
            for offset, (machine, bridge) in enumerate(BRIDGED.items())
        },
        links=root / 'links',
        links_fail=root / 'links-fail',
        addresses=root / 'addresses',
        leased=root / 'leased',
        published=root / 'published',
        dig_status=root / 'dig-status',
        sony_list_fails=root / 'sony-list-fails',
        leases=root / pd_lease.LEASES.lstrip('/'),
        kernel_log=root / gateway.KERNEL_LOG.lstrip('/'),
        firmware_record=root / gateway.FIRMWARE_RECORD.lstrip('/'),
        firmware_installed=root / gateway.FIRMWARE_INSTALLED.lstrip('/'),
        now=root / 'now',
        netns=root / 'netns',
        gone=root / 'gone',
        machinectl_calls=logs / 'machinectl',
        nsenter_calls=logs / 'nsenter',
        check_calls=logs / 'packages',
        ip_calls=logs / 'ip',
        neighbor=root / 'neighbor',
        vtysh_fails=root / 'vtysh-fails',
        vtysh_calls=logs / 'vtysh',
        upnp=root / 'upnp',
        psql_warns=root / 'psql-warns',
        psql_fails=root / 'psql-fails',
        psql_calls=logs / 'psql',
    )
    # `machinectl` as the device's systemd answers for a machine whose init is
    # not systemd: `show` names the leader of a running machine and knows no
    # other, and `shell` is refused either way, since machined starts its command
    # through the guest's systemd over the guest's bus, which these machines do
    # not run. Any other verb is refused as one the stand-in does not model.
    _stub(
        Path(systemd.tools) / 'machinectl',
        f'echo "$*" >>{device.machinectl_calls}\n'
        'verb= machine= property= value=\n'
        'for argument; do\n'
        '    case $argument in\n'
        '    --property=*) property=${argument#--property=} ;;\n'
        '    --value) value=1 ;;\n'
        '    -*) ;;\n'
        '    *) if [ -z "$verb" ]; then verb=$argument; elif [ -z "$machine" ]; then machine=$argument; fi ;;\n'
        '    esac\n'
        'done\n'
        f'running() {{ [ ! -e {root / "gone"}/"$machine" ] && systemctl is-active --quiet "systemd-nspawn@$machine.service"; }}\n'
        'case $verb in\n'
        'show)\n'
        '    if [ "$property" != Leader ] || [ -z "$value" ]; then\n'
        '        echo "stand-in machinectl: show is modeled for --property=Leader --value only" >&2; exit 1\n'
        '    fi\n'
        '    running || { echo "Could not get path to machine: No machine \'$machine\' known" >&2; exit 1; }\n'
        '    case $machine in\n'
        + ''.join(f'    {machine}) echo {leader} ;;\n' for machine, leader in LEADERS.items())
        + '    esac ;;\n'
        'shell)\n'
        '    running || { echo "Failed to get shell PTY: No machine \'$machine\' known" >&2; exit 1; }\n'
        '    echo "Failed to get shell PTY: There is no system bus in container $machine." >&2; exit 1 ;;\n'
        '*) echo "stand-in machinectl: the verb $verb is not modeled" >&2; exit 1 ;;\n'
        'esac\n',
    )
    # `nsenter --target <pid> --mount -- <command>`, into the overlay member's
    # leader: there the overlay image's client answers its `info` with what the
    # case set. `nsenter --target <pid> --net -- ip -o link show host0`, into
    # any leader: the `host0` its network namespace holds, which one in the
    # host's namespace holds none of, as `ip` says of a device it does not
    # have. Nothing else is modeled.
    overlay_leader = LEADERS[OVERLAY.service.name]
    _stub(
        Path(systemd.tools) / 'nsenter',
        f'echo "$*" >>{device.nsenter_calls}\n'
        'target=$2\n'
        'case "$1 $3 $4" in\n'
        '"--target --mount --")\n'
        '    shift 4\n'
        f'    if [ "$target" != {overlay_leader} ] || [ "$*" != "{gateway.ZEROTIER_CLI} info" ]; then\n'
        '        echo "stand-in nsenter: only the overlay member runs a command, its client\'s info, not $*" >&2\n'
        '        exit 1\n'
        '    fi\n'
        f'    cat {device.member} ;;\n'
        '"--target --net --")\n'
        '    shift 4\n'
        '    if [ "$*" != "ip -o link show host0" ]; then\n'
        '        echo "stand-in nsenter: a network namespace is asked for its host0 only, not $*" >&2; exit 1\n'
        '    fi\n'
        f'    [ -e {device.netns}/"$target" ] || {{ echo \'Device "host0" does not exist.\' >&2; exit 1; }}\n'
        f'    [ ! -e {device.netns}/"$target".warn ] || cat {device.netns}/"$target".warn >&2\n'
        f'    cat {device.netns}/"$target" ;;\n'
        '*) echo "stand-in nsenter: modeled for --target <leader> --mount|--net -- <command> only, not $*" >&2; exit 1 ;;\n'
        'esac\n',
    )
    packages = root / persistence.PACKAGES_SCRIPT
    _stub(
        packages,
        f'echo "$*" >>{device.check_calls}\n[ -e {device.check_fails} ] || exit 0\ncat {device.check_fails}\nexit 1\n',
    )
    _ = device.member.write_text(ONLINE)
    # `ip -<family> rule show`, which prints the rules a case set for that
    # family, `ip -o link show`, which prints the device's links, and
    # `ip -6 -o addr show dev <bridge> scope global`, which prints the
    # bridge's addresses a case set, or what `ip` says of a device it does not
    # have, and `ip -4 -o addr show dev <the WAN port> scope global`, which
    # prints the address it leases; nothing else is modeled.
    _stub(
        tools / 'ip',
        f'echo "$*" >>{device.ip_calls}\n'
        'case "$*" in\n'
        f'-?" rule show") cat {device.rules}/"${{1#-}}" ;;\n'
        f'"-o link show") [ ! -e {device.links_fail} ] || {{ cat {device.links_fail} >&2; exit 1; }}; cat {device.links} ;;\n'
        '"-6 -o addr show dev "*" scope global")\n'
        f'    [ -e {device.addresses}/"$6" ] || {{ echo "Device \\"$6\\" does not exist." >&2; exit 1; }}\n'
        f'    cat {device.addresses}/"$6" ;;\n'
        f'"-4 -o addr show dev {WAN_INTERFACE} scope global") cat {device.leased} ;;\n'
        '*) echo "stand-in ip: modeled for -<family> rule show, -o link show and -6 -o addr show only, not $*" >&2\n'
        '    exit 1 ;;\n'
        'esac\n',
    )
    _ = device.leased.write_text(_leasing(WAN_ADDRESS))
    # `dig +<option>… @<resolver> <name> A|AAAA`, which prints what a case set
    # and exits with the status it set; any other name or type is not modeled.
    _stub(
        tools / 'dig',
        'for argument; do case $argument in +*) ;; *) asked="${asked:-} $argument" ;; esac; done\n'
        'rtype=${asked##* }\n'
        'name=${asked#" @"*" "}; name=${name% "$rtype"}\n'
        f'if [ "$asked" != " @{gateway.PUBLIC_RESOLVER} $name $rtype" ] || {{ [ "$rtype" != A ] && [ "$rtype" != AAAA ]; }} || [ ! -e {device.published}/"$name.$rtype" ]; then\n'
        '    echo "stand-in dig: modeled for the A or AAAA record of a public name alone, not$asked" >&2; exit 1\n'
        'fi\n'
        f'cat {device.published}/"$name.$rtype"\n'
        f'exit "$(cat {device.dig_status} 2>/dev/null || echo 0)"\n',
    )
    for target in UPLINKS:
        _ = (device.published / f'{target.name}.A').write_text(_answered(WAN_ADDRESS, rtype='A', name=target.name))
        _ = (device.published / f'{target.name}.AAAA').write_text(
            _answered(_expected_v6(target), rtype='AAAA', name=target.name)
        )
    for bridge, subnet in DELEGATED.items():
        _ = (device.addresses / bridge).write_text(_holding(bridge, subnet))
    _ = device.leases.write_text(LEASE)
    # `curl <option>… <url>` of the list of Sony's names, which succeeds, or
    # fails as it does on an answer that is an error; no other URL is modeled.
    _stub(
        tools / 'curl',
        'for url; do :; done\n'
        f'if [ "$url" != {conventions.gateway.SONY_LIST_URL} ]; then\n'
        '    echo "stand-in curl: modeled for the list of Sony names alone, not $url" >&2; exit 1\n'
        'fi\n'
        f'[ ! -e {device.sony_list_fails} ] || {{ cat {device.sony_list_fails} >&2; exit 22; }}\n',
    )
    # `date +%s` gives the time a case set for now; every other question goes
    # to the host's `date`, which reads a log's times as the device's does.
    _stub(
        tools / 'date',
        f'if [ "$*" = +%s ]; then cat {device.now}; exit 0; fi\nexec /usr/bin/date "$@"\n',
    )
    # The device's `zstd`, as a program of its own rather than a link, so that
    # a case that takes it away writes over nothing outside the device.
    _stub(tools / 'zstd', f'exec {pinned_tools.located("zstd")} "$@"\n')
    _ = device.now.write_text(f'{int(MORNING.timestamp())}\n')
    _ = device.kernel_log.write_text(CLEAN)
    _ = device.firmware_record.write_text(FIRMWARE_RECORD)
    _ = device.firmware_installed.write_text(f'{RELEASE[1]}\n')
    # `vtysh -c 'show bgp neighbors <peer> json'`, which prints what the case
    # set, or fails with what it set; nothing else is modeled.
    _stub(
        tools / gateway.VTYSH,
        f'echo "$*" >>{device.vtysh_calls}\n'
        f'case "$*" in\n'
        f'"-c show bgp neighbors {PEER} json")\n'
        f'    if [ -e {device.vtysh_fails} ]; then cat {device.vtysh_fails} >&2; exit "$(cat {device.vtysh_fails}.status)"; fi\n'
        f'    cat {device.neighbor}\n'
        f'    exit "$(cat {device.neighbor}.status 2>/dev/null || echo 0)" ;;\n'
        '*) echo "stand-in vtysh: modeled for -c \'show bgp neighbors <peer> json\' only, not $*" >&2; exit 1 ;;\n'
        'esac\n',
    )
    _ = device.neighbor.write_text(NEIGHBOR)
    # `runuser -u postgres -- psql -XAt <connection> -c <query>`, which prints
    # what the case set for the networks that opt in to UPnP, or fails with
    # what it set; nothing else is modeled.
    _stub(
        tools / 'runuser',
        f'printf "%s\\n" "$*" >>{device.psql_calls}\n'
        f'if [ "$1 $2 $3 $4 $5 $7" != "-u {gateway.CONTROLLER_DB_USER} -- {gateway.PSQL} -XAt -c" ] || [ $# -ne 8 ]; then\n'
        '    echo "stand-in runuser: modeled for -u <user> -- psql -XAt <connection> -c <query> only, not $*" >&2; exit 1\n'
        'fi\n'
        f'[ ! -e {device.psql_warns} ] || cat {device.psql_warns} >&2\n'
        f'if [ -e {device.psql_fails} ]; then cat {device.psql_fails} >&2; exit "$(cat {device.psql_fails}.status)"; fi\n'
        f'cat {device.upnp}\n',
    )
    _ = device.upnp.write_text(SERVER_LAN_OPTED_IN)
    _write_ports(device)
    for family in RULE_FAMILIES:
        _ = (device.rules / family).write_text(RULES)
    # `systemctl --version` as Debian's systemd answers it, the release first;
    # every other question goes to the stand-in systemd.
    _stub(
        tools / 'systemctl',
        f'if [ "$*" = --version ]; then\n'
        f'    release=$(cat {device.systemd_release})\n'
        '    echo "systemd $release ($release.1-1)"\n'
        '    echo "+PAM +AUDIT +SELINUX"\n'
        '    exit 0\n'
        'fi\n'
        f'exec {Path(systemd.tools) / "systemctl"} "$@"\n',
    )
    # `dpkg-query -W -f '${Version}' dash` as dpkg answers it: the version
    # alone, with no newline, or, for a package it does not know, its refusal
    # and exit status 1. Nothing else is modeled.
    _stub(
        tools / 'dpkg-query',
        'if [ "$*" != "-W -f \\${Version} dash" ]; then\n'
        '    echo "stand-in dpkg-query: modeled for -W -f \'\\${Version}\' dash only, not $*" >&2; exit 1\n'
        'fi\n'
        f'[ -e {device.dash_version} ] || {{ echo "dpkg-query: no packages found matching dash" >&2; exit 1; }}\n'
        f'cat {device.dash_version}\n',
    )
    _stub(
        tools / gateway.PYTHON,
        'if [ "$*" != --version ]; then\n'
        '    echo "stand-in python3: modeled for --version only, not $*" >&2; exit 1\n'
        'fi\n'
        f'[ -e {device.python_version} ] || {{ echo "python3: not found" >&2; exit 127; }}\n'
        f'cat {device.python_version}\n',
    )
    base = gateway.DEVICE_BASE
    _ = (root / 'etc' / 'debian_version').write_text(f'{base.debian_release}.11\n')
    _ = device.dash_version.write_text(base.dash_version)
    _ = device.python_version.write_text('Python 3.13.5\n')
    _link_bin_sh(root, base.shell)
    _ = device.systemd_release.write_text(str(_systemd_release(terminate_signals_nspawn=base.terminate_signals_nspawn)))

    proxy = caddy() if legacy is None else caddy(legacy)
    with invented_hosts.standing_in():
        rendered = gateway.health_program(
            caddy=proxy,
            resolvers=RESOLVERS,
            overlay_daemon=OVERLAY,
            peer=PEER,
            bridges=tuple(gateway.NETWORK_BRIDGES.values()),
            uplinks=ddns.uplink_targets(gateway.NETWORK_BRIDGES),
            packages_script=str(packages),
            root=str(root),
        )
    _ = device.program.write_text(rendered)
    device.program.chmod(0o755)

    for unit in gateway.DELIVERED_UNITS:
        _ = (live / unit).write_text(
            f'[Unit]\nDescription={unit}\n[Service]\nType=oneshot\n[Install]\nWantedBy=multi-user.target\n'
        )
        systemd.enable(unit)
        systemd.activate(unit)
    systemd.ship('systemd-nspawn@.service')
    for unit in MACHINE_UNITS:
        systemd.activate(unit)
    # networkd as the firmware runs it, told what the runtime declares, and
    # managing none of the device's links.
    systemd.ship(persistence.NETWORKD_UNIT)
    systemd.activate(persistence.NETWORKD_UNIT)
    _ = (etc_networkd / nspawn.NETWORKD_DROPIN).write_text(nspawn.networkd_dropin())
    for name, kind in (('lo', 'loopback'), ('eth8', 'ether'), ('br0', 'bridge'), (PORT, 'veth')):
        systemd.link(name, kind=kind)
    _ = systemd.take_calls()
    return device


@dataclass
class _Reading:
    status: int
    lines: list[str]
    errors: str


def _read(device: _Device, *args: str) -> _Reading:
    """Run the executable once, as `ssh gw /data/custom/bin/gateway-health` would."""
    completed = process_sessions.run(
        [*device_shell.argv(gateway.HEALTH_PROGRAM, device.program), *args],
        # The device's zone, so a time the reading gives in UTC is one it
        # converted, as it must on the device.
        env={'PATH': f'{device.tools}:{device.systemd.tools}:/usr/bin:/bin', 'TZ': DEVICE_ZONE},
        text=True,
        timeout=30,
    )
    return _Reading(status=completed.returncode, lines=completed.stdout.splitlines(), errors=completed.stderr)


def _findings(reading: _Reading) -> list[re.Match[str]]:
    findings = [FINDING.match(line) for line in reading.lines]
    assert all(findings), reading.lines
    return [finding for finding in findings if finding is not None]


def test_a_healthy_device_gives_no_output_and_exit_status_zero(tmp_path: Path) -> None:
    device = _device(tmp_path)

    reading = _read(device)

    assert (reading.status, reading.lines, reading.errors) == (0, [], '')


def _stop_a_machine(device: _Device) -> None:
    device.systemd.stop(RESOLVERS[-1].unit_name)


def _fail_the_boot_chain(device: _Device) -> None:
    device.systemd.failing(persistence.UDM_BOOT_UNIT)
    device.systemd.stop(persistence.UDM_BOOT_UNIT)


def _disable_a_unit(device: _Device) -> None:
    _ = process_sessions.run(
        [os.path.join(device.systemd.tools, 'systemctl'), '--quiet', 'disable', nspawn.WATCHDOG_UNIT],
        timeout=30,
        check=True,
    )


def _stop_a_unit(device: _Device) -> None:
    device.systemd.stop(gateway.access.CONVERGER_UNIT)


def _answering(neighbor: Mapping[str, object]) -> str:
    """An answer of the BGP daemon's, printed as `vtysh` prints one: two-space indents, no space after a colon."""
    return json.dumps(neighbor, indent=2, separators=(',', ':')) + '\n'


def _recorded() -> dict[str, dict[str, object]]:
    return json.loads(NEIGHBOR)


def _remove_vtysh(device: _Device) -> None:
    (device.tools / gateway.VTYSH).unlink()


def _stop_the_suite(device: _Device) -> None:
    _ = device.vtysh_fails.write_text(f'{NO_SUITE}\n')
    _ = Path(f'{device.vtysh_fails}.status').write_text('1')


def _drop_the_neighbor(device: _Device) -> None:
    _ = device.neighbor.write_text(NO_SUCH_NEIGHBOR)


def _peer_at_another_as(device: _Device) -> None:
    recorded = _recorded()
    recorded[str(PEER)]['remoteAs'] = conventions.CLUSTER_ASN + 1
    _ = device.neighbor.write_text(_answering(recorded))


#: A bridged machine whose name is too long for its port to carry it whole, and one whose is not.
SHORTENED = next(machine for machine in BRIDGED if port_name(machine) != f'vb-{machine}')
WHOLE = next(machine for machine in BRIDGED if port_name(machine) == f'vb-{machine}')


def _detach_a_port(device: _Device) -> None:
    device.ports[SHORTENED].master = None
    _write_ports(device)


def _move_a_port_to_another_bridge(device: _Device) -> None:
    device.ports[WHOLE].master = 'br0'
    _write_ports(device)


def _take_the_member_offline(device: _Device) -> None:
    _ = device.member.write_text(OFFLINE)


def _leave_a_member_uncached(device: _Device) -> None:
    _ = device.check_fails.write_text('packages: the offline cache in /data/custom/dpkg holds no deb of rsync\n')


#: A Debian revision of the declared dash within its release, the shape a
#: stable update gives one.
DASH_REVISION = f'{gateway.DEVICE_BASE.dash_version}+deb{gateway.DEVICE_BASE.debian_release}u1'


def _move_the_debian_release(device: _Device) -> None:
    _ = (device.root / 'etc' / 'debian_version').write_text(f'{int(gateway.DEVICE_BASE.debian_release) + 1}.1\n')


def _revise_dash(device: _Device) -> None:
    _ = device.dash_version.write_text(DASH_REVISION)


def _another_shell() -> str:
    """A shell `/bin/sh` could resolve to that is not the declared one."""
    return next(shell for shell in ('/bin/bash', '/bin/mksh') if shell != gateway.DEVICE_BASE.shell)


def _replace_bin_sh(device: _Device) -> None:
    _link_bin_sh(device.root, _another_shell())


def _move_systemd_across_the_terminate_release(device: _Device) -> None:
    moved = not gateway.DEVICE_BASE.terminate_signals_nspawn
    _ = device.systemd_release.write_text(str(_systemd_release(terminate_signals_nspawn=moved)))


def _remove_python3(device: _Device) -> None:
    device.python_version.unlink()


def _downgrade_python3(device: _Device) -> None:
    _ = device.python_version.write_text('Python 3.11.9\n')


def _losing_the_main_rule(family: str) -> Callable[[_Device], None]:
    """The deviation in which networkd removed the rules of `family` it did not create, the other family untouched."""

    def lose_the_main_rule(device: _Device) -> None:
        _ = (device.rules / family).write_text(RULES_WITHOUT_MAIN)

    return lose_the_main_rule


def _let_networkd_manage_a_port(device: _Device) -> None:
    device.systemd.link(PORT, kind='veth', setup='configured')


#: One of the options the declared drop-in turns off.
GUARDED = next(iter(nspawn.FOREIGN_MANAGEMENT))


def _turn_an_option_back_on_in_a_later_drop_in(device: _Device) -> None:
    later = f'9{nspawn.NETWORKD_DROPIN}'
    assert later > nspawn.NETWORKD_DROPIN
    _ = (device.etc_networkd / later).write_text(f'[{nspawn.NETWORKD_SECTION}]\n{GUARDED}=yes\n')


#: A /64 of the read prefix that is not the one the read gave the cluster
#: network's bridge: where the firmware puts the bridge when it numbers the
#: bridges anew under the same prefix.
RENUMBERED_SUBNET = IPv6Network('2001:db8:83:1714::/64')


def _renumber_the_bridge(device: _Device) -> None:
    """The firmware numbered the bridge anew since the last run: the bridge, its lease line, and its AAAA on another /64."""
    _ = (device.addresses / BRIDGE).write_text(_holding(BRIDGE, RENUMBERED_SUBNET))
    _ = device.leases.write_text(_renumbered(LEASE, {BRIDGE: RENUMBERED_SUBNET}))
    for target in UPLINKS:
        if target.bridge == BRIDGE:
            _ = (device.published / f'{target.name}.AAAA').write_text(
                _answered(
                    _expected_v6(target, {**DELEGATED, BRIDGE: RENUMBERED_SUBNET}), rtype='AAAA', name=target.name
                )
            )


def _rotate_the_prefix(device: _Device) -> None:
    """The ISP moved the prefix since the last run: every bridge, lease line, and AAAA on the new one."""
    moved_subnets: dict[str, IPv6Network] = {}
    for bridge, subnet in DELEGATED.items():
        moved = IPv6Network(str(subnet).replace('2001:db8:83:171', '2001:db8:84:2'))
        moved_subnets[bridge] = moved
        _ = (device.addresses / bridge).write_text(_holding(bridge, moved))
    _ = device.leases.write_text(LEASE.replace('2001:db8:83:171', '2001:db8:84:2'))
    for target in UPLINKS:
        _ = (device.published / f'{target.name}.AAAA').write_text(
            _answered(_expected_v6(target, moved_subnets), rtype='AAAA', name=target.name)
        )


def _overlap_the_rotation(device: _Device) -> None:
    """Rotation overlap: every bridge holds both its old deprecated /64 and its new preferred /64 beside its ULA."""
    moved_subnets: dict[str, IPv6Network] = {}
    for bridge, old_subnet in DELEGATED.items():
        moved = IPv6Network(str(old_subnet).replace('2001:db8:83:171', '2001:db8:84:2'))
        moved_subnets[bridge] = moved
        deprecated = (
            f'9: {bridge}    inet6 {_gateway_address(old_subnet)}/{old_subnet.prefixlen} '
            'scope global deprecated dynamic noprefixroute \\       '
            'valid_lft 3600sec preferred_lft 0sec\n'
        )
        _ = (device.addresses / bridge).write_text(deprecated + _holding(bridge, moved))
    _ = device.leases.write_text(LEASE.replace('2001:db8:83:171', '2001:db8:84:2'))
    for target in UPLINKS:
        _ = (device.published / f'{target.name}.AAAA').write_text(
            _answered(_expected_v6(target, moved_subnets), rtype='AAAA', name=target.name)
        )


def _change_prefix_length(prefix: str, *, bridge: str | None = None) -> Callable[[_Device], None]:
    """Rewrite `$3` in `pd.leases` to `prefix` (another length than `/60`) for one bridge or all, keeping `$4` matching."""

    def mutate(device: _Device) -> None:
        lines: list[str] = []
        for line in LEASE.splitlines():
            fields = line.split(' ')
            if bridge is None or fields[1] == bridge:
                fields[2] = prefix
            lines.append(' '.join(fields))
        _ = device.leases.write_text(''.join(f'{line}\n' for line in lines))

    return mutate


def _rewrite_bridges_lease_field(index: int, value: str) -> Callable[[_Device], None]:
    """Replace field `index` (0-based) on `BRIDGE`'s line in `pd.leases` with `value`."""

    def mutate(device: _Device) -> None:
        lines: list[str] = []
        for line in LEASE.splitlines():
            fields = line.split(' ')
            if fields[1] == BRIDGE:
                fields[index] = value
            lines.append(' '.join(fields))
        _ = device.leases.write_text(''.join(f'{line}\n' for line in lines))

    return mutate


def _take_the_bridge_away(device: _Device) -> None:
    (device.addresses / BRIDGE).unlink()
    for target in UPLINKS:
        if target.bridge == BRIDGE:
            _ = (device.published / f'{target.name}.AAAA').write_text(_answered(rtype='AAAA', name=target.name))


def _remove_the_lease(device: _Device) -> None:
    device.leases.unlink()


def _drop_the_bridges_lease_line(device: _Device) -> None:
    _ = device.leases.write_text(''.join(line for line in LEASE.splitlines(keepends=True) if f' {BRIDGE} ' not in line))


def _duplicate_the_bridges_lease_line(
    extra_prefix: str = '2001:db8:83:1710::/60', extra_subnet: str = '2001:db8:83:1714::/64'
) -> Callable[[_Device], None]:
    """Append a second `(eth8, BRIDGE)` line to `pd.leases`."""

    def mutate(device: _Device) -> None:
        extra = f'{WAN_INTERFACE} {BRIDGE} {extra_prefix} {extra_subnet} 1794796588156 1794796588156\n'
        _ = device.leases.write_text(LEASE + extra)

    return mutate


def _name_another_subnet_in_the_lease(device: _Device) -> None:
    _ = device.leases.write_text(_renumbered(LEASE, {BRIDGE: RENUMBERED_SUBNET}))


def _opt_the_server_lan_out(device: _Device) -> None:
    _ = device.upnp.write_text('')


def _opt_another_network_in(device: _Device) -> None:
    _ = device.upnp.write_text(SERVER_LAN_OPTED_IN + IOT_OPTED_IN)


def _stop_the_controller_database(device: _Device) -> None:
    _ = device.psql_fails.write_text(
        'psql: error: connection to server on socket "/var/run/postgresql/.s.PGSQL.5434" failed: No such file or directory\n'
        '\tIs the server running locally and accepting connections on that socket?\n'
    )
    _ = Path(f'{device.psql_fails}.status').write_text('2')


def _misshape_the_bridges_lease_line(device: _Device) -> None:
    _ = device.leases.write_text(
        ''.join(
            line.rstrip('\n') + ' 0\n' if f' {BRIDGE} ' in line else line for line in LEASE.splitlines(keepends=True)
        )
    )


def _lease_another_address(device: _Device) -> None:
    """The home has a new IPv4 address, and the A record still names the one before it."""
    _ = (device.published / f'{FRONT}.A').write_text(_answered(FORMER_ADDRESS, rtype='A'))


def _publish_no_address(device: _Device) -> None:
    """The A record is gone, and the name still exists via its AAAA."""
    _ = (device.published / f'{FRONT}.A').write_text(_answered(rtype='A'))


def _fail_at_the_public_resolver(device: _Device) -> None:
    """The resolver could not find out: `dig` got its answer, so it exits 0."""
    _ = (device.published / f'{FRONT}.A').write_text(_answered(rtype='A', status='SERVFAIL'))


def _publish_a_second_address(device: _Device) -> None:
    """A second A record stands beside the daemon's, at an address the home does not hold."""
    _ = (device.published / f'{FRONT}.A').write_text(_answered(WAN_ADDRESS, FORMER_ADDRESS, rtype='A'))


def _publish_wrong_aaaa(device: _Device) -> None:
    """The published AAAA still names a former prefix rather than the bridge's live /64."""
    _ = (device.published / f'{FRONT}.AAAA').write_text(_answered(FORMER_V6, rtype='AAAA'))


def _publish_no_aaaa(device: _Device) -> None:
    """The AAAA record is missing while the bridge holds a preferred global /64."""
    _ = (device.published / f'{FRONT}.AAAA').write_text(_answered(rtype='AAAA'))


def _publish_a_second_aaaa(device: _Device) -> None:
    """A duplicate AAAA stands beside the live EUI-64 address."""
    _ = (device.published / f'{FRONT}.AAAA').write_text(
        _answered(_expected_v6(CLUSTER_UPLINK), FORMER_V6, rtype='AAAA')
    )


def _fail_aaaa_at_the_public_resolver(device: _Device) -> None:
    """The resolver returns SERVFAIL for AAAA while A is healthy."""
    _ = (device.published / f'{FRONT}.AAAA').write_text(_answered(rtype='AAAA', status='SERVFAIL'))


def _lose_the_public_resolver(device: _Device) -> None:
    for name in PUBLIC_NAMES:
        for rtype in ('A', 'AAAA'):
            _ = (device.published / f'{name}.{rtype}').write_text(
                f';; communications error to {gateway.PUBLIC_RESOLVER}#53: timed out\n;; no servers could be reached\n'
            )
    _ = device.dig_status.write_text('9\n')


def _lose_the_sony_list(device: _Device) -> None:
    _ = device.sony_list_fails.write_text('curl: (22) The requested URL returned error: 502\n')


def _lose_carrier_within_the_window(device: _Device) -> None:
    _ = device.kernel_log.write_text(LOSSES)


#: What a shell says of a `zstd` that is not there.
NO_ZSTD = 'zstd: not found'


def _remove_the_kernel_log(device: _Device) -> None:
    device.kernel_log.unlink()


def _link_up(at: datetime) -> str:
    """A line of the kernel's log at `at`, stamped at the device's offset, that is no loss."""
    return f'{at.astimezone(ZoneInfo(DEVICE_ZONE)).isoformat()} DMSE kernel: r8125: {WAN_INTERFACE}: link up\n'


#: The latest a log can start and still leave no time between two runs unread.
LATEST_START = MORNING - gateway.CHECK_SPACING


def _start_the_kernel_log_after_the_run_before(device: _Device) -> None:
    _ = device.kernel_log.write_text(_link_up(LATEST_START + timedelta(minutes=1)))


def _take_zstd_away(device: _Device) -> None:
    _stub(device.tools / 'zstd', f'echo "{NO_ZSTD}" >&2\nexit 127\n')


def _compress_a_rotated_log_in_another_form(device: _Device) -> None:
    _write_rotated(device, '.2.bz2', bz2.compress(LOSSES.encode()), written=MORNING - timedelta(hours=1))


def _truncate_a_rotated_log(device: _Device) -> None:
    _rotate(device, '.2.zst', CLEAN, written=MORNING - timedelta(hours=1), kept=0.5)


def _empty_the_kernel_log(device: _Device) -> None:
    _ = device.kernel_log.write_text('')


def _run_the_release_before(device: _Device) -> None:
    """The device a release behind, so that the one its console's record names is an offer."""
    _ = device.firmware_installed.write_text(f'{RELEASE_BEFORE[1]}\n')


def _empty_the_installed_release(device: _Device) -> None:
    _ = device.firmware_installed.write_text('')


def _remove_the_consoles_record(device: _Device) -> None:
    device.firmware_record.unlink()


def _empty_the_consoles_record(device: _Device) -> None:
    _ = device.firmware_record.write_text('')


def _rewriting(old: str, new: str) -> Callable[[_Device], None]:
    """The console's record with the first `old` in it replaced: the latest release's, where a key stands twice."""

    def rewrite(device: _Device) -> None:
        record = device.firmware_record.read_text()
        assert old in record
        _ = device.firmware_record.write_text(record.replace(old, new, 1))

    return rewrite


def _move_the_clock(device: _Device, now: datetime) -> None:
    """The device read at `now`, its console having fetched the record as long before as it had before `MORNING`."""
    _ = device.now.write_text(f'{int(now.timestamp())}\n')
    record = device.firmware_record.read_text()
    _ = device.firmware_record.write_text(
        record.replace(_milliseconds(FETCHED), _milliseconds(now - (MORNING - FETCHED)))
    )


def _fetching_the_record_at(at: datetime) -> Callable[[_Device], None]:
    return _rewriting(f'cachedAt: {_milliseconds(FETCHED)}', f'cachedAt: {_milliseconds(at)}')


@pytest.mark.parametrize(
    ('deviation', 'subject', 'playbook'),
    [
        (_stop_a_machine, RESOLVERS[-1].unit_name, gateway.PLAYBOOKS.machine),
        (_detach_a_port, SHORTENED, gateway.PLAYBOOKS.port),
        (_move_a_port_to_another_bridge, WHOLE, gateway.PLAYBOOKS.port),
        (_fail_the_boot_chain, persistence.UDM_BOOT_UNIT, gateway.PLAYBOOKS.boot_chain),
        (_disable_a_unit, nspawn.WATCHDOG_UNIT, gateway.PLAYBOOKS.unit),
        (_stop_a_unit, gateway.access.CONVERGER_UNIT, gateway.PLAYBOOKS.unit),
        (_remove_vtysh, str(PEER), gateway.PLAYBOOKS.routing),
        (_stop_the_suite, str(PEER), gateway.PLAYBOOKS.routing),
        (_drop_the_neighbor, str(PEER), gateway.PLAYBOOKS.routing),
        (_peer_at_another_as, str(PEER), gateway.PLAYBOOKS.routing),
        (_take_the_member_offline, conventions.gateway.OVERLAY.name, gateway.PLAYBOOKS.overlay),
        (_leave_a_member_uncached, f'{persistence.PACKAGES_SCRIPT} --check', gateway.PLAYBOOKS.packages),
        (_move_the_debian_release, '/etc/debian_version', gateway.PLAYBOOKS.base),
        (_revise_dash, 'dash', gateway.PLAYBOOKS.base),
        (_replace_bin_sh, '/bin/sh', gateway.PLAYBOOKS.base),
        (_move_systemd_across_the_terminate_release, 'systemd', gateway.PLAYBOOKS.base),
        (_remove_python3, gateway.PYTHON, gateway.PLAYBOOKS.base),
        (_downgrade_python3, gateway.PYTHON, gateway.PLAYBOOKS.base),
        (_losing_the_main_rule('4'), 'ip -4 rule', gateway.PLAYBOOKS.networkd),
        (_losing_the_main_rule('6'), 'ip -6 rule', gateway.PLAYBOOKS.networkd),
        (_let_networkd_manage_a_port, PORT, gateway.PLAYBOOKS.networkd),
        (_turn_an_option_back_on_in_a_later_drop_in, GUARDED, gateway.PLAYBOOKS.networkd),
        (_change_prefix_length('2001:db8:83:1700::/56', bridge=BRIDGE), BRIDGE, gateway.PLAYBOOKS.prefix_len),
        (_change_prefix_length('2001:db8:83:1713::/64', bridge=BRIDGE), BRIDGE, gateway.PLAYBOOKS.prefix_len),
        (_take_the_bridge_away, BRIDGE, gateway.PLAYBOOKS.lease),
        (_drop_the_bridges_lease_line, BRIDGE, gateway.PLAYBOOKS.lease),
        (_duplicate_the_bridges_lease_line(), BRIDGE, gateway.PLAYBOOKS.lease),
        (
            _duplicate_the_bridges_lease_line('2001:db8:83:1700::/56', '2001:db8:83:1713::/64'),
            BRIDGE,
            gateway.PLAYBOOKS.lease,
        ),
        (_name_another_subnet_in_the_lease, BRIDGE, gateway.PLAYBOOKS.lease),
        (_misshape_the_bridges_lease_line, BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(2, 'not-a-prefix'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(2, '2001:db8::/129'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(2, '2001:db8:83:1713::/80'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(2, '2001:db8:83:1713::/60'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(2, '2001:db8:83:1710::1/60'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(2, '2001:db8:83:1720::/60'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(2, '2001:db8:9999::/60'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(3, '2001:db8:83:1713::/80'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(3, '2001:db8:83:1713::1/64'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_rewrite_bridges_lease_field(4, 'soon'), BRIDGE, gateway.PLAYBOOKS.lease),
        (_opt_the_server_lan_out, str(conventions.SERVER_LAN.v4), gateway.PLAYBOOKS.upnp),
        (_opt_another_network_in, str(conventions.IOT_VLAN.v4), gateway.PLAYBOOKS.upnp),
        (_stop_the_controller_database, 'networkconf', gateway.PLAYBOOKS.upnp),
        (_lease_another_address, FRONT, gateway.PLAYBOOKS.uplink),
        (_publish_no_address, FRONT, gateway.PLAYBOOKS.uplink),
        (_publish_a_second_address, FRONT, gateway.PLAYBOOKS.uplink),
        (_fail_at_the_public_resolver, FRONT, gateway.PLAYBOOKS.uplink),
        (_publish_wrong_aaaa, FRONT, gateway.PLAYBOOKS.uplink),
        (_publish_no_aaaa, FRONT, gateway.PLAYBOOKS.uplink),
        (_publish_a_second_aaaa, FRONT, gateway.PLAYBOOKS.uplink),
        (_fail_aaaa_at_the_public_resolver, FRONT, gateway.PLAYBOOKS.uplink),
        (_lose_the_sony_list, 'sony-list', gateway.PLAYBOOKS.sony_list),
        (_lose_carrier_within_the_window, WAN_INTERFACE, gateway.PLAYBOOKS.carrier),
        (_remove_the_kernel_log, WAN_INTERFACE, gateway.PLAYBOOKS.carrier),
        (_start_the_kernel_log_after_the_run_before, WAN_INTERFACE, gateway.PLAYBOOKS.carrier),
        (_empty_the_kernel_log, WAN_INTERFACE, gateway.PLAYBOOKS.carrier),
        (_take_zstd_away, WAN_INTERFACE, gateway.PLAYBOOKS.carrier),
        (_truncate_a_rotated_log, WAN_INTERFACE, gateway.PLAYBOOKS.carrier),
        (_compress_a_rotated_log_in_another_form, WAN_INTERFACE, gateway.PLAYBOOKS.carrier),
        (_run_the_release_before, 'unifi-os', gateway.PLAYBOOKS.offer),
        (_empty_the_installed_release, 'unifi-os', gateway.PLAYBOOKS.offer_unread),
        (_remove_the_consoles_record, 'unifi-os', gateway.PLAYBOOKS.offer_unread),
        (_empty_the_consoles_record, 'unifi-os', gateway.PLAYBOOKS.offer_unread),
        (_rewriting(f'  version: {RELEASE[0]}\n', ''), 'unifi-os', gateway.PLAYBOOKS.offer_unread),
        (_rewriting(f'ubnt_version: {RELEASE[1]}', 'ubnt_version:'), 'unifi-os', gateway.PLAYBOOKS.offer_unread),
        (_rewriting(f'  cachedAt: {_milliseconds(FETCHED)}\n', ''), 'unifi-os', gateway.PLAYBOOKS.offer_unread),
        (
            _rewriting(f'cachedAt: {_milliseconds(FETCHED)}', 'cachedAt: never'),
            'unifi-os',
            gateway.PLAYBOOKS.offer_unread,
        ),
        (_fetching_the_record_at(MORNING - timedelta(hours=73)), 'unifi-os', gateway.PLAYBOOKS.offer_unread),
        (_fetching_the_record_at(MORNING + timedelta(hours=2)), 'unifi-os', gateway.PLAYBOOKS.offer_unread),
        (_rewriting('releaseChannel: release', 'releaseChannel: beta'), 'console-updates', gateway.PLAYBOOKS.updates),
        (_rewriting('releaseChannel: release\n', ''), 'console-updates', gateway.PLAYBOOKS.updates),
        (_rewriting('  schedule: null', "  schedule: '0 3 * * *'"), 'console-updates', gateway.PLAYBOOKS.updates),
        (_rewriting('  schedule: null', '  schedule:\n    hour: 3'), 'console-updates', gateway.PLAYBOOKS.updates),
        (
            _rewriting('includeApplications: false', 'includeApplications: true'),
            'console-updates',
            gateway.PLAYBOOKS.updates,
        ),
    ],
    ids=[
        'machine',
        'port-detached',
        'port-elsewhere',
        'boot-chain',
        'unit-disabled',
        'unit-inactive',
        'no-vtysh',
        'no-suite',
        'no-neighbor',
        'another-as',
        'member-offline',
        'cache',
        'debian-release',
        'dash',
        'bin-sh',
        'systemd',
        'no-python3',
        'old-python3',
        'no-main-rule-v4',
        'no-main-rule-v6',
        'managed-link',
        'option-on',
        'prefix-len-56',
        'prefix-len-64',
        'no-bridge',
        'no-lease-line',
        'lease-duplicate-line',
        'lease-duplicate-line-other-length',
        'lease-elsewhere',
        'lease-misshapen',
        'lease-bad-prefix',
        'lease-prefix-len-overflow',
        'lease-prefix-longer-than-64',
        'lease-host-bits-in-prefix-boundary',
        'lease-host-bits-in-prefix-low',
        'lease-subnet-outside-prefix-boundary',
        'lease-subnet-outside-prefix-high',
        'lease-non-64-subnet',
        'lease-host-bits-in-subnet',
        'lease-non-integer-lifetime',
        'upnp-server-lan-out',
        'upnp-other-network-in',
        'upnp-no-database',
        'front-off-the-lease',
        'front-with-no-record',
        'front-with-a-second-record',
        'public-resolver-failing',
        'front-wrong-aaaa',
        'front-no-aaaa',
        'front-second-aaaa',
        'public-resolver-failing-aaaa',
        'sony-list-not-served',
        'carrier-lost',
        'no-kernel-log',
        'kernel-log-starts-after-the-run-before',
        'kernel-log-empty',
        'no-zstd',
        'rotated-log-truncated',
        'rotated-log-in-another-form',
        'release-offered',
        'no-installed-release',
        'no-console-record',
        'console-record-empty',
        'no-offered-release',
        'offered-build-empty',
        'no-fetch-time',
        'fetch-time-no-number',
        'record-too-old',
        'record-ahead-of-the-clock',
        'channel-moved',
        'no-channel',
        'update-scheduled',
        'update-scheduled-as-a-mapping',
        'applications-included',
    ],
)
def test_each_deviation_is_exactly_one_finding_that_names_its_subject_and_its_playbook(
    tmp_path: Path, deviation: Callable[[_Device], None], subject: str, playbook: str
) -> None:
    """One thing wrong is one line, and the line says what is wrong and where its playbook is.

    The playbook is named by its title in gateway.md §3, which is where the
    reader of the morning's mail goes next: a title that is not a bullet there
    is a finding with no procedure behind it (architecture.md §4.3).
    """
    device = _device(tmp_path)
    deviation(device)

    reading = _read(device)

    findings = _findings(reading)
    assert reading.status == 1
    assert [(finding['subject'], finding['title']) for finding in findings] == [(subject, playbook)], reading.lines
    assert playbook in playbook_titles()


def test_a_member_on_the_tcp_relay_is_online(tmp_path: Path) -> None:
    """`TUNNELED` is a member that reaches its roots over the relay: reachable, so nothing to report."""
    device = _device(tmp_path)
    _ = device.member.write_text(TUNNELED)

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_an_answer_after_a_retry_is_read_as_the_answer_it_is(tmp_path: Path) -> None:
    """`dig` writes of a try that timed out among its answers, and exits 0 once the next one is answered."""
    device = _device(tmp_path)
    _ = (device.published / f'{FRONT}.A').write_text(
        f';; communications error to {gateway.PUBLIC_RESOLVER}#53: timed out\n{_answered(WAN_ADDRESS, rtype="A")}'
    )

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_reading_14_ignores_deprecated_and_ula_and_accepts_uncanonicalized_aaaa(tmp_path: Path) -> None:
    """Flagged /64s and ULAs are ignored even with higher preferred_lft; highest preferred_lft wins; expanded AAAA matches."""
    device = _device(tmp_path)
    rejected = (
        f'9: {BRIDGE}    inet6 2001:db8:83:1700::1/64 scope global deprecated dynamic noprefixroute \\       '
        'valid_lft 99999sec preferred_lft 99999sec\n'
        f'9: {BRIDGE}    inet6 2001:db8:83:1701::1/64 scope global tentative dynamic noprefixroute \\       '
        'valid_lft 99999sec preferred_lft 99999sec\n'
        f'9: {BRIDGE}    inet6 2001:db8:83:1702::1/64 scope global dadfailed dynamic noprefixroute \\       '
        'valid_lft 99999sec preferred_lft 99999sec\n'
    )
    shorter_valid = (
        f'9: {BRIDGE}    inet6 2001:db8:83:1703::1/64 scope global dynamic noprefixroute \\       '
        'valid_lft 86313sec preferred_lft 300sec\n'
    )
    preferred = _holding(BRIDGE, DELEGATED[BRIDGE])
    _ = (device.addresses / BRIDGE).write_text(rejected + shorter_valid + preferred)
    expanded = IPv6Address(_expected_v6(CLUSTER_UPLINK)).exploded
    _ = (device.published / f'{FRONT}.AAAA').write_text(_answered(expanded, rtype='AAAA'))

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


@pytest.mark.parametrize(
    ('flags', 'preferred_lft'),
    [
        ('deprecated ', '14313sec'),
        ('tentative ', '14313sec'),
        ('dadfailed ', '14313sec'),
        ('', '0sec'),
    ],
    ids=['deprecated', 'tentative', 'dadfailed', 'preferred-lft-0sec'],
)
def test_reading_14_rejects_non_preferred_bridge_addresses_when_alone(
    tmp_path: Path, flags: str, preferred_lft: str
) -> None:
    """When the bridge holds only a flagged or zero-preferred-lifetime /64, reading 14 derives nothing."""
    device = _device(tmp_path)
    addr = f'{_gateway_address(DELEGATED[BRIDGE])}/{DELEGATED[BRIDGE].prefixlen}'
    _ = (device.addresses / BRIDGE).write_text(
        f'9: {BRIDGE}    inet6 {addr} scope global {flags}dynamic noprefixroute \\       '
        f'valid_lft 86313sec preferred_lft {preferred_lft}\n'
    )

    # Reading 9 sees the expected address; reading 14 derives nothing and flags the still-published AAAA.
    findings = _findings(_read(device))
    assert [(f['subject'], f['title']) for f in findings] == [(FRONT, gateway.PLAYBOOKS.uplink)]

    # Once AAAA is absent, reading 14 goes silent.
    _ = (device.published / f'{FRONT}.AAAA').write_text(_answered(rtype='AAAA'))
    reading = _read(device)
    assert (reading.status, reading.lines) == (0, [])


def test_reading_14_reports_stale_aaaa_when_bridge_has_no_global_prefix_and_is_silent_once_deleted(
    tmp_path: Path,
) -> None:
    """With only ULA on the bridge, a still-published AAAA is an uplink finding; once deleted, reading 14 is silent."""
    device = _device(tmp_path)
    _ = (device.addresses / BRIDGE).write_text(_addresses(BRIDGE, 'fd1a:665f:8bcb:70::1/64'))

    # Bridge lacks global /64 -> reading 9 reports the bridge AND reading 14 reports stale AAAA.
    findings = _findings(_read(device))
    assert {(f['subject'], f['title']) for f in findings} == {
        (BRIDGE, gateway.PLAYBOOKS.lease),
        (FRONT, gateway.PLAYBOOKS.uplink),
    }

    # Once kluster-ddns deletes AAAA after grace, reading 14 is silent and only reading 9 reports the bridge.
    _ = (device.published / f'{FRONT}.AAAA').write_text(_answered(rtype='AAAA'))
    findings = _findings(_read(device))
    assert [(f['subject'], f['title']) for f in findings] == [(BRIDGE, gateway.PLAYBOOKS.lease)]


def test_reading_14_combines_a_and_aaaa_mismatches_into_one_finding_per_name(tmp_path: Path) -> None:
    """When both A and AAAA disagree for a name, reading 14 emits one combined finding naming both."""
    device = _device(tmp_path)
    _lease_another_address(device)
    _publish_wrong_aaaa(device)

    (finding,) = _findings(_read(device))

    assert (finding['subject'], finding['title']) == (FRONT, gateway.PLAYBOOKS.uplink)
    assert FORMER_ADDRESS in finding['state']
    assert FORMER_V6 in finding['state']


@pytest.mark.parametrize(
    ('deviation', 'playbook'),
    [
        (_change_prefix_length('2001:db8:83:1700::/56'), gateway.PLAYBOOKS.prefix_len),
        (_remove_the_lease, gateway.PLAYBOOKS.lease),
    ],
    ids=['prefix-length-changed', 'no-lease'],
)
def test_what_moves_every_network_is_a_finding_for_each(
    tmp_path: Path, deviation: Callable[[_Device], None], playbook: str
) -> None:
    """A changed delegated prefix length or missing lease affects every bridge, so each declared bridge is named."""
    device = _device(tmp_path)
    deviation(device)

    findings = _findings(_read(device))

    assert [(finding['subject'], finding['title']) for finding in findings] == [
        (bridge, playbook) for bridge in DELEGATED
    ]


@pytest.mark.parametrize(
    'event',
    [_rotate_the_prefix, _renumber_the_bridge, _overlap_the_rotation],
    ids=['prefix-rotated', 'bridge-renumbered', 'rotation-overlap'],
)
def test_routine_prefix_changes_and_rotation_overlap_are_no_finding(
    tmp_path: Path, event: Callable[[_Device], None]
) -> None:
    """Routine `/60` rotations, bridge renumbers, and overlap windows with deprecated + new `/64`s produce zero findings."""
    device = _device(tmp_path)
    event(device)

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_non_canonical_ipv6_spellings_in_lease_and_bridge_match(tmp_path: Path) -> None:
    """Expanded IPv6 spellings in `pd.leases` and `ip -6 -o addr show` compare canonically."""
    device = _device(tmp_path)
    subnet = DELEGATED[BRIDGE]
    expanded_net = f'{subnet.network_address.exploded}/64'
    expanded_gw = f'{_gateway_address(subnet).exploded}/64'
    _rewrite_bridges_lease_field(3, expanded_net)(device)
    _ = (device.addresses / BRIDGE).write_text(_addresses(BRIDGE, expanded_gw, 'fd1a:665f:8bcb:70::1/64'))

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_delegated_prefix_length_change_quotes_prefix_and_declared_length(tmp_path: Path) -> None:
    """A changed delegated prefix length emits only `prefix_len` per bridge, quoting the lease prefix and `/60`."""
    device = _device(tmp_path)
    _change_prefix_length('2001:db8:83:1700::/56')(device)

    findings = _findings(_read(device))

    assert [(finding['subject'], finding['title']) for finding in findings] == [
        (bridge, gateway.PLAYBOOKS.prefix_len) for bridge in DELEGATED
    ]
    for finding in findings:
        assert '2001:db8:83:1700::/56' in finding['state']
        assert f'/{conventions.DELEGATED_PREFIX_LEN}' in finding['state']


def test_every_declared_playbook_title_exists_in_gateway_md_section_3() -> None:
    """Every title on `Playbooks` resolves to a bullet in `gateway.md §3`."""
    assert set(asdict(gateway.PLAYBOOKS).values()) <= playbook_titles()


def test_a_host_off_the_wan_address_is_the_one_name_reported(tmp_path: Path) -> None:
    """Each name is held to the port by its own record: one host's passing record does not answer for another's."""
    device = _device(tmp_path)
    name = invented_hosts.SSH_HOSTS[0].name
    _ = (device.published / f'{name}.A').write_text(_answered(FORMER_ADDRESS, rtype='A', name=name))

    (finding,) = _findings(_read(device))

    assert (finding['subject'], finding['title']) == (name, gateway.PLAYBOOKS.uplink)
    assert FORMER_ADDRESS in finding['state']


def test_with_no_public_resolver_every_public_name_is_a_finding(tmp_path: Path) -> None:
    """Each name is asked for by itself, so an uplink that is down says so of each."""
    device = _device(tmp_path)
    _lose_the_public_resolver(device)

    findings = _findings(_read(device))

    assert [(finding['subject'], finding['title']) for finding in findings] == [
        (name, gateway.PLAYBOOKS.uplink) for name in PUBLIC_NAMES
    ]


def test_a_resolver_that_fails_is_not_read_as_a_record_that_is_gone(tmp_path: Path) -> None:
    """The two send whoever reads the finding to different places, so its words tell them apart."""
    device = _device(tmp_path)
    _fail_at_the_public_resolver(device)

    (line,) = _read(device).lines

    assert 'SERVFAIL' in line
    assert 'no address' not in line


def test_a_member_offline_is_reported_with_what_its_client_said(tmp_path: Path) -> None:
    device = _device(tmp_path)
    _take_the_member_offline(device)

    (finding,) = _findings(_read(device))

    assert finding['state'] == f'zerotier-cli info: {OFFLINE}'


@pytest.mark.parametrize(
    ('deviation', 'machine', 'master'),
    [(_detach_a_port, SHORTENED, None), (_move_a_port_to_another_bridge, WHOLE, 'br0')],
    ids=['detached', 'elsewhere'],
)
def test_a_port_off_its_bridge_is_reported_by_the_name_the_device_gives_it(
    tmp_path: Path, deviation: Callable[[_Device], None], machine: str, master: str | None
) -> None:
    """The finding names the machine, and quotes the port as the device names it, which is not always `vb-<machine>`.

    nspawn shortens a port name longer than an interface name may be, so the
    reading finds the port from the machine's own end of the pair; the operator
    then reaches it by the name the finding quotes. Beside it are the bridge
    the declaration names and the master the device reports, where it reports
    one.
    """
    device = _device(tmp_path)
    deviation(device)

    (finding,) = _findings(_read(device))

    assert finding['subject'] == machine
    assert device.ports[machine].name in finding['state']
    assert BRIDGED[machine] in finding['state']
    assert master is None or master in finding['state']


def test_a_port_the_reading_cannot_find_is_a_finding(tmp_path: Path) -> None:
    """A running machine whose end of the pair names no port is reported, not passed over as attached.

    The finding carries what `ip` said in the machine's namespace, which is
    where the operator starts.
    """
    device = _device(tmp_path)
    (device.netns / LEADERS[WHOLE]).unlink()

    (finding,) = _findings(_read(device))

    assert (finding['subject'], finding['title']) == (WHOLE, gateway.PLAYBOOKS.port)
    assert 'Device "host0" does not exist.' in finding['state']


def test_what_a_namespace_writes_to_stderr_is_not_read_as_its_answer(tmp_path: Path) -> None:
    """A warning ahead of the `host0` line leaves the line the answer, so a healthy port stays silent."""
    device = _device(tmp_path)
    _ = (device.netns / f'{LEADERS[WHOLE]}.warn').write_text("nsenter: a warning of the tool's own\n")

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_a_machine_that_stops_between_the_two_questions_is_one_finding(tmp_path: Path) -> None:
    """Its unit still read active, and machined no longer knows it: one finding, carrying machined's refusal."""
    device = _device(tmp_path)
    _ = (device.gone / WHOLE).write_text('')

    (finding,) = _findings(_read(device))

    assert (finding['subject'], finding['title']) == (WHOLE, gateway.PLAYBOOKS.port)
    assert f"No machine '{WHOLE}' known" in finding['state']


def test_a_port_the_device_does_not_list_is_a_finding(tmp_path: Path) -> None:
    """A `host0` that names a link the device does not hold is reported, not passed over as attached."""
    device = _device(tmp_path)
    device.ports[WHOLE].listed = False
    _write_ports(device)

    (finding,) = _findings(_read(device))

    assert (finding['subject'], finding['title']) == (WHOLE, gateway.PLAYBOOKS.port)
    assert str(device.ports[WHOLE].index) in finding['state']


def test_a_device_whose_links_cannot_be_listed_reports_every_bridged_machine(tmp_path: Path) -> None:
    """With no list of the device's links, no port can be read as attached, so each machine on a bridge is a finding.

    Each carries what `ip` said, which separates a listing that failed from a
    port the listing did not hold.
    """
    device = _device(tmp_path)
    refusal = 'Cannot send link request: Operation not permitted'
    _ = device.links_fail.write_text(f'{refusal}\n')

    findings = _findings(_read(device))

    assert {finding['subject'] for finding in findings} == set(BRIDGED)
    assert {finding['title'] for finding in findings} == {gateway.PLAYBOOKS.port}
    assert all(refusal in finding['state'] for finding in findings)


def test_the_cache_finding_carries_the_reasons_the_package_script_gave(tmp_path: Path) -> None:
    device = _device(tmp_path)
    _ = device.check_fails.write_text('packages: first reason\npackages: second reason\n')

    (finding,) = _findings(_read(device))

    assert finding['state'] == 'first reason; second reason'


def test_with_the_settings_files_gone_every_declared_machine_is_a_finding(tmp_path: Path) -> None:
    """A firmware update that does not carry `/etc` across takes the machines' settings files with it.

    Nothing starts a machine whose settings are gone, so every declared machine
    is down, and the device holds no list of them any more. The reading's list
    is the declaration's, rendered into it, so it reports every one; a list read
    off `/etc/systemd/nspawn` would report nothing at the moment it matters.
    """
    device = _device(tmp_path)
    for unit in MACHINE_UNITS:
        device.systemd.stop(unit)

    findings = _findings(_read(device))

    assert {finding['subject'] for finding in findings} == set(MACHINE_UNITS)
    assert {finding['title'] for finding in findings} == {gateway.PLAYBOOKS.machine}


def test_a_point_release_of_the_declared_debian_release_is_no_finding(tmp_path: Path) -> None:
    """The base is the major release, which is what the dash pin follows, so a point release moves nothing."""
    device = _device(tmp_path)
    _ = (device.root / 'etc' / 'debian_version').write_text(f'{gateway.DEVICE_BASE.debian_release}.12\n')

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


@pytest.mark.parametrize(
    ('deviation', 'read'),
    [
        (_move_the_debian_release, f'{int(gateway.DEVICE_BASE.debian_release) + 1}.1'),
        (_revise_dash, DASH_REVISION),
        (_replace_bin_sh, _another_shell()),
    ],
    ids=['debian-release', 'dash', 'bin-sh'],
)
def test_a_base_finding_says_what_the_device_read_on_the_devices_terms(
    tmp_path: Path, deviation: Callable[[_Device], None], read: str
) -> None:
    """What the finding quotes is the device's own path, with the stand-in's tree taken off it."""
    device = _device(tmp_path)
    deviation(device)

    (finding,) = _findings(_read(device))

    assert read in finding['state']
    assert str(device.root) not in finding['state']


#: The declared dash and a Debian revision of it, each of which can be the declared one.
DASH_VERSIONS = (gateway.DEVICE_BASE.dash_version, DASH_REVISION)


@pytest.mark.parametrize('declared', DASH_VERSIONS, ids=['release', 'revision'])
def test_the_dash_package_is_read_against_the_declared_version_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, declared: str
) -> None:
    """The declared version passes, and any other is a finding, a Debian revision within the same release among them.

    The suite runs the device's scripts under the package's own build, so a
    revision that adds a patch moves what they may say though the upstream
    release and the Debian release stay where they were.
    """
    monkeypatch.setattr(gateway, 'DEVICE_BASE', replace(gateway.DEVICE_BASE, dash_version=declared))
    device = _device(tmp_path)
    assert _read(device).lines == []

    other = next(version for version in DASH_VERSIONS if version != declared)
    _ = device.dash_version.write_text(other)

    (finding,) = _findings(_read(device))
    assert (finding['subject'], finding['title']) == ('dash', gateway.PLAYBOOKS.base)
    assert other in finding['state']


def test_a_dpkg_that_knows_no_dash_package_is_a_finding(tmp_path: Path) -> None:
    """A device on which dpkg has no `dash` is not taken for one with the declared version."""
    device = _device(tmp_path)
    device.dash_version.unlink()

    reading = _read(device)

    (finding,) = _findings(reading)
    assert (finding['subject'], finding['title']) == ('dash', gateway.PLAYBOOKS.base)
    assert reading.errors == ''


@pytest.mark.parametrize('shell', ['/bin/dash', '/usr/bin/dash'], ids=['bin', 'merged-usr'])
def test_the_shell_is_read_against_the_declared_one_wherever_it_lives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shell: str
) -> None:
    """A base with a merged `/usr` resolves `/bin/sh` outside `/bin`, and that is a declaration like any other."""
    monkeypatch.setattr(gateway, 'DEVICE_BASE', replace(gateway.DEVICE_BASE, shell=shell))
    device = _device(tmp_path)
    assert _read(device).lines == []

    _replace_bin_sh(device)

    (finding,) = _findings(_read(device))
    assert (finding['subject'], finding['title']) == ('/bin/sh', gateway.PLAYBOOKS.base)


@pytest.mark.parametrize('terminate_signals_nspawn', [False, True], ids=['below', 'from'])
def test_systemd_is_read_against_the_declared_side_of_the_terminate_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, terminate_signals_nspawn: bool
) -> None:
    """Either side can be the declared one: the release next to the boundary on that side passes, and across it is a finding."""
    monkeypatch.setattr(
        gateway, 'DEVICE_BASE', replace(gateway.DEVICE_BASE, terminate_signals_nspawn=terminate_signals_nspawn)
    )
    device = _device(tmp_path)
    assert _read(device).lines == []

    _move_systemd_across_the_terminate_release(device)

    (finding,) = _findings(_read(device))
    assert (finding['subject'], finding['title']) == ('systemd', gateway.PLAYBOOKS.base)


def test_a_systemctl_that_names_no_release_is_a_finding(tmp_path: Path) -> None:
    """An answer the reading cannot place on either side of the release is not taken for the declared side."""
    device = _device(tmp_path)
    _ = device.systemd_release.write_text('unknown')

    reading = _read(device)

    (finding,) = _findings(reading)
    assert (finding['subject'], finding['title']) == ('systemd', gateway.PLAYBOOKS.base)
    assert reading.errors == ''


def test_a_networkd_that_is_not_running_is_not_asked_about_its_links(tmp_path: Path) -> None:
    """A daemon that is not running manages nothing, whatever a stale state file says about a link."""
    device = _device(tmp_path)
    device.systemd.stop(persistence.NETWORKD_UNIT)
    _let_networkd_manage_a_port(device)
    _ = device.systemd.take_calls(NETWORKCTL)

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])
    assert device.systemd.take_calls(NETWORKCTL) == []


def test_an_option_turned_on_by_an_earlier_drop_in_is_turned_off_by_the_declared_one(tmp_path: Path) -> None:
    """Drop-ins apply in name order and the last assignment wins, so only a later file can undo the declared one."""
    device = _device(tmp_path)
    earlier = f'0{nspawn.NETWORKD_DROPIN}'
    assert earlier < nspawn.NETWORKD_DROPIN
    _ = (device.etc_networkd / earlier).write_text(f'[{nspawn.NETWORKD_SECTION}]\n{GUARDED}=yes\n')

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_an_option_a_later_drop_in_spells_otherwise_is_read_as_networkd_reads_it(tmp_path: Path) -> None:
    """A boolean has more spellings than `yes`, and the finding says what networkd is left with, not the characters."""
    device = _device(tmp_path)
    _ = (device.etc_networkd / f'9{nspawn.NETWORKD_DROPIN}').write_text(f'[{nspawn.NETWORKD_SECTION}]\n{GUARDED}=on\n')

    (finding,) = _findings(_read(device))

    assert finding['subject'] == GUARDED
    assert finding['state'].startswith('reads yes'), finding['state']


@pytest.mark.parametrize('later', [f'{GUARDED}=\n', f'{GUARDED}=maybe\n'], ids=['emptied', 'unparsable'])
def test_an_assignment_networkd_cannot_parse_leaves_the_earlier_value_standing(tmp_path: Path, later: str) -> None:
    """networkd ignores an assignment that does not parse as a boolean, an empty one included.

    So a later drop-in holding one leaves the declared value in force, and the
    reading reports nothing: a finding there would name an exposure networkd
    does not have.
    """
    device = _device(tmp_path)
    _ = (device.etc_networkd / f'9{nspawn.NETWORKD_DROPIN}').write_text(f'[{nspawn.NETWORKD_SECTION}]\n{later}')

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_with_no_networkd_configuration_on_disk_every_guarded_option_is_a_finding(tmp_path: Path) -> None:
    """A firmware update that does not carry `/etc` across takes the drop-in, and every option is back at its default."""
    device = _device(tmp_path)
    (device.etc_networkd / nspawn.NETWORKD_DROPIN).unlink()

    findings = _findings(_read(device))

    assert {finding['subject'] for finding in findings} == set(nspawn.FOREIGN_MANAGEMENT)
    assert {finding['title'] for finding in findings} == {gateway.PLAYBOOKS.networkd}


@pytest.mark.parametrize('state', ['Idle', 'Connect', 'Active', 'Established'])
def test_the_sessions_state_is_not_read(tmp_path: Path, state: str) -> None:
    """The daemon holding the declared peer is the reading; the session is down until the worker peers.

    `Idle` is the recorded answer itself.
    """
    device = _device(tmp_path)
    recorded = _recorded()
    recorded[str(PEER)]['bgpState'] = state
    _ = device.neighbor.write_text(_answering(recorded))

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_a_remote_as_inside_another_object_is_not_the_peers(tmp_path: Path) -> None:
    """The peer's remote AS is its own object's key, whatever an object nested ahead of it says.

    The recorded answer holds nested objects of its own; one ahead of the key,
    naming another AS, is not what the peer is held at, either way round.
    """
    device = _device(tmp_path)
    recorded = _recorded()
    peer = recorded[str(PEER)]
    recorded[str(PEER)] = {'nested': {'remoteAs': conventions.CLUSTER_ASN + 1}, **peer}
    _ = device.neighbor.write_text(_answering(recorded))
    assert _read(device).lines == []

    recorded[str(PEER)] = {
        'nested': {'remoteAs': conventions.CLUSTER_ASN},
        **peer,
        'remoteAs': conventions.CLUSTER_ASN + 1,
    }
    _ = device.neighbor.write_text(_answering(recorded))
    (finding,) = _findings(_read(device))
    assert finding['state'] == f'neighbor at remote AS {conventions.CLUSTER_ASN + 1}, not {conventions.CLUSTER_ASN}'


def test_a_peer_with_no_remote_as_is_a_finding(tmp_path: Path) -> None:
    device = _device(tmp_path)
    recorded = _recorded()
    del recorded[str(PEER)]['remoteAs']
    _ = device.neighbor.write_text(_answering(recorded))

    (finding,) = _findings(_read(device))

    assert (finding['subject'], finding['title']) == (str(PEER), gateway.PLAYBOOKS.routing)


def test_a_neighbor_held_for_another_peer_is_not_the_declared_one(tmp_path: Path) -> None:
    """An answer naming a peer is an answer about that peer."""
    device = _device(tmp_path)
    _ = device.neighbor.write_text(_answering({'192.0.2.99': _recorded()[str(PEER)]}))

    (finding,) = _findings(_read(device))

    assert finding['state'] == 'the BGP daemon holds no such neighbor'


def test_a_suite_that_is_not_running_is_reported_with_what_vtysh_said(tmp_path: Path) -> None:
    """The answer the gateway gives with no BGP configuration on the site, which the cure starts from."""
    device = _device(tmp_path)
    _stop_the_suite(device)

    (finding,) = _findings(_read(device))

    assert finding['state'] == f'{gateway.VTYSH} answered {NO_SUITE} (exit 1)'


@pytest.mark.parametrize('status', [0, 1])
def test_a_neighbor_the_daemon_does_not_hold_is_one_finding_whatever_vtysh_exits(tmp_path: Path, status: int) -> None:
    """Whether `vtysh` exits non-zero on that answer was not read on the gateway, so neither is assumed."""
    device = _device(tmp_path)
    _drop_the_neighbor(device)
    _ = Path(f'{device.neighbor}.status').write_text(str(status))

    reading = _read(device)

    (finding,) = _findings(reading)
    assert (reading.status, finding['subject'], finding['title']) == (1, str(PEER), gateway.PLAYBOOKS.routing)


def _site_blocks(caddyfile: str) -> set[str]:
    """The zone of each site block in a `Caddyfile`: each block is one wildcard certificate."""
    return set(re.findall(r'^\*\.(\S+) \{$', caddyfile, re.MULTILINE))


#: One row under the retiring zone, for the site block and the certificate it brings.
LEGACY_ROW = conventions.gateway.LegacyVhost(
    label='row', upstream=conventions.gateway.PlainUpstream(host='192.0.2.10', port=8096)
)


@pytest.mark.parametrize('legacy', [(LEGACY_ROW,), ()], ids=['one-row', 'no-legacy'])
def test_the_certificate_list_is_one_name_per_site_block_at_the_proxys_address(
    tmp_path: Path, legacy: tuple[conventions.gateway.LegacyVhost, ...]
) -> None:
    """A renewal fails per zone, so the probe is per certificate, and a certificate is a site block.

    Each line is the proxy's address and one name, because the site blocks
    refuse a name they do not serve: the probe goes to the address with the
    name as its SNI. With no row in the legacy census its block is not rendered,
    and the list is the primary zone's alone.
    """
    device = _device(tmp_path, legacy=legacy)
    zones = _site_blocks(container.caddyfile(caddy(legacy)))

    reading = _read(device, '--certificates')

    assert reading.status == 0
    probes = [line.split(' ') for line in reading.lines]
    assert {address for address, _ in probes} == {str(conventions.gateway.CADDY.address)}
    assert sorted(name.split('.', 1)[1] for _, name in probes) == sorted(zones)
    assert len(probes) == (2 if legacy else 1)


def _tree(root: Path) -> dict[str, tuple[int, bytes | None]]:
    """Every path under `root` with its mode and its content, the stand-in systemd's own records left out.

    Those are read through the stand-in instead: the verbs it was asked, and
    the enabled and active sets they leave.
    """
    tree: dict[str, tuple[int, bytes | None]] = {}
    for directory, subdirectories, files in os.walk(root):
        if Path(directory) == root:
            subdirectories.remove(SYSTEMD)
        for name in (*subdirectories, *files):
            path = Path(directory, name)
            stat = path.lstat()
            tree[str(path.relative_to(root))] = (stat.st_mode, path.read_bytes() if path.is_file() else None)
    return tree


def _healthy(_: _Device) -> None:
    pass


@pytest.mark.parametrize(
    'deviation',
    [
        _healthy,
        _stop_a_machine,
        _detach_a_port,
        _fail_the_boot_chain,
        _take_the_member_offline,
        _leave_a_member_uncached,
        _losing_the_main_rule('6'),
        _let_networkd_manage_a_port,
        _turn_an_option_back_on_in_a_later_drop_in,
        _stop_the_suite,
        _peer_at_another_as,
        _rotate_the_prefix,
        _change_prefix_length('2001:db8:83:1700::/56'),
        _name_another_subnet_in_the_lease,
        _opt_another_network_in,
        _lease_another_address,
        _lose_carrier_within_the_window,
        _run_the_release_before,
    ],
)
def test_the_reading_writes_nothing(tmp_path: Path, deviation: Callable[[_Device], None]) -> None:
    """Healthy or not, a reading asks and changes nothing: no systemctl verb that acts, no file touched.

    The package script is asked only for `--check`, the mode that writes
    nothing (its own suite holds that), the overlay member only for
    `zerotier-cli info`, run in its leader's mount namespace, and a bridged
    machine only to show its `host0`, in its leader's network namespace.
    networkd is asked only to list its links and to assemble its configuration,
    the kernel only to list its rules and its links, the BGP daemon only to
    show the session's peer, a public resolver only for the front's record, and
    the controller's database only for the
    networks that opt in to UPnP, in a session the server holds read-only.
    """
    device = _device(tmp_path)
    deviation(device)
    before = (_tree(device.root), device.systemd.enabled, device.systemd.active)
    _ = device.systemd.take_calls()

    _ = _read(device)

    assert {call.split()[0] for call in device.systemd.take_calls()} <= {'is-active', 'is-enabled'}
    assert device.check_calls.read_text().splitlines() == ['--check']
    assert {call.split()[0] for call in device.machinectl_calls.read_text().splitlines()} == {'show'}
    assert {call.split(' -- ', 1)[1] for call in device.nsenter_calls.read_text().splitlines()} == {
        f'{gateway.ZEROTIER_CLI} info',
        'ip -o link show host0',
    }
    assert {call.split(' ', 1)[1] for call in device.ip_calls.read_text().splitlines()} == {
        'rule show',
        'link show',
        *(f'-o addr show dev {interface} scope global' for interface in (*DELEGATED, WAN_INTERFACE)),
    }
    assert {call.split()[0] for call in device.systemd.take_calls(NETWORKCTL)} == {'list'}
    assert {call.split()[-2] for call in device.systemd.take_calls(SYSTEMD_ANALYZE)} == {'cat-config'}
    assert set(device.vtysh_calls.read_text().splitlines()) == {f'-c show bgp neighbors {PEER} json'}
    (asked,) = set(device.psql_calls.read_text().splitlines())
    assert 'default_transaction_read_only=on' in asked
    assert (_tree(device.root), device.systemd.enabled, device.systemd.active) == before


def test_a_bridge_off_its_lease_subnet_is_reported_with_what_it_holds(tmp_path: Path) -> None:
    """When the bridge and its `pd.leases` line disagree, the finding quotes what the bridge holds beside the lease's `::1/64`."""
    device = _device(tmp_path)
    _name_another_subnet_in_the_lease(device)
    held = DELEGATED[BRIDGE]

    (finding,) = _findings(_read(device))

    assert finding['title'] == gateway.PLAYBOOKS.lease
    assert finding['state'] == (
        f'holds {_gateway_address(held)}/{held.prefixlen} fd1a:665f:8bcb:70::1/64, '
        f'not {_gateway_address(RENUMBERED_SUBNET)}/{RENUMBERED_SUBNET.prefixlen}'
    )


def test_a_bridge_the_device_does_not_have_is_reported_with_what_ip_said(tmp_path: Path) -> None:
    device = _device(tmp_path)
    _take_the_bridge_away(device)

    (finding,) = _findings(_read(device))

    assert finding['title'] == gateway.PLAYBOOKS.lease
    assert f'Device "{BRIDGE}" does not exist.' in finding['state']


def test_a_malformed_lease_line_is_quoted_whole(tmp_path: Path) -> None:
    device = _device(tmp_path)
    _misshape_the_bridges_lease_line(device)

    (finding,) = _findings(_read(device))

    (line,) = (line for line in device.leases.read_text().splitlines() if f' {BRIDGE} ' in line)
    assert finding['title'] == gateway.PLAYBOOKS.lease
    assert finding['state'] == f"{device.leases} reads '{line}', which is not a valid PD lease line"


def test_what_the_database_client_writes_to_stderr_is_not_read_as_a_network(tmp_path: Path) -> None:
    """A client that answers and warns is an answer: its warning is no network, and the networks it printed are read."""
    device = _device(tmp_path)
    _ = device.psql_warns.write_text('could not change directory to "/root": Permission denied\n')

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_a_database_that_fails_is_quoted_with_its_exit_status(tmp_path: Path) -> None:
    """A database that does not answer is one finding, with every line the client said and its exit status."""
    device = _device(tmp_path)
    _stop_the_controller_database(device)
    _ = device.psql_warns.write_text('could not change directory to "/root": Permission denied\n')

    (finding,) = _findings(_read(device))

    assert finding['subject'] == 'networkconf'
    assert 'could not change directory' in finding['state']
    assert '.s.PGSQL.5434" failed: No such file or directory' in finding['state']
    assert finding['state'].endswith('(exit 2)')


def test_a_lease_renewed_with_the_same_prefix_is_no_finding(tmp_path: Path) -> None:
    """The lifetimes move on every renewal, so the reading holds the line's shape and its /64, never its lifetimes."""
    device = _device(tmp_path)
    _ = device.leases.write_text(LEASE.replace('1794796588156', '1794796590000'))

    assert _read(device).lines == []


@pytest.mark.parametrize('args', [('--check',), ('--certificates', 'extra')])
def test_an_argument_it_does_not_take_reads_nothing(tmp_path: Path, args: tuple[str, ...]) -> None:
    """A mistyped mode is refused on stderr rather than taken for the reading, so its exit status is not a verdict."""
    device = _device(tmp_path)

    reading = _read(device, *args)

    assert (reading.status, reading.lines) == (2, [])
    assert 'usage' in reading.errors
    assert device.systemd.take_calls() == []
    assert not device.check_calls.exists()


def _losses_in(log: str) -> list[datetime]:
    """The time of each `link down` in `log`, read by its RFC 3339 stamp."""
    return [datetime.fromisoformat(line.split(' ', 1)[0]) for line in log.splitlines() if line.endswith(' link down')]


def _utc(at: datetime) -> str:
    """`at` as a finding gives a time."""
    return at.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def test_each_loss_of_carrier_in_the_window_is_reported_by_its_time_in_utc(tmp_path: Path) -> None:
    """One finding carries every loss of the window, each at its time in UTC, and none from before."""
    device = _device(tmp_path)
    _lose_carrier_within_the_window(device)

    (finding,) = _findings(_read(device))

    since = MORNING - gateway.CARRIER_WINDOW
    within = [loss for loss in _losses_in(LOSSES) if loss >= since]
    before = [loss for loss in _losses_in(LOSSES) if loss < since]
    assert within and before
    times = re.findall(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', finding['state'])
    assert times == [_utc(loss) for loss in within]


@pytest.mark.parametrize('runs', [1, 2], ids=['the-next-run', 'the-run-after-one-that-was-lost'])
def test_a_loss_just_after_a_daily_run_is_reported_by_a_later_one(tmp_path: Path, runs: int) -> None:
    """The timer's greatest spacing leaves no time unread, nor do two of them, which is one run lost between."""
    device = _device(tmp_path)
    _lose_carrier_within_the_window(device)
    last = max(_losses_in(LOSSES))
    run_before = last - timedelta(seconds=1)
    _move_the_clock(device, run_before + runs * gateway.CHECK_SPACING)

    (finding,) = _findings(_read(device))

    assert _utc(last) in finding['state']


def test_a_loss_older_than_the_window_is_not_reported(tmp_path: Path) -> None:
    device = _device(tmp_path)
    _lose_carrier_within_the_window(device)
    last = max(_losses_in(LOSSES))
    _move_the_clock(device, last + gateway.CARRIER_WINDOW + timedelta(minutes=1))

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def _rotate(device: _Device, suffix: str, log: str, *, written: datetime, kept: float = 1) -> None:
    """Put `log` in the file rotated out as `suffix`, last written at `written`, compressed where `suffix` says so.

    `kept` is the part of the file that is there, from its front: less than 1 is a file cut short.
    """
    whole = log.encode()
    if suffix.endswith('.zst'):
        whole = process_sessions.run([pinned_tools.located('zstd')], input=whole, timeout=30, check=True).stdout
    _write_rotated(device, suffix, whole[: int(len(whole) * kept)], written=written)


def _write_rotated(device: _Device, suffix: str, held: bytes, *, written: datetime) -> None:
    """Put `held` in the file rotated out as `suffix`, last written at `written`."""
    rotated = Path(f'{device.kernel_log}{suffix}')
    _ = rotated.write_bytes(held)
    os.utime(rotated, (written.timestamp(), written.timestamp()))


@pytest.mark.parametrize('suffix', ['.1', '.2.zst', '-20261204'])
def test_a_loss_in_a_rotated_log_is_read_with_the_current_one(tmp_path: Path, suffix: str) -> None:
    """The window can straddle a rotation, so a loss a rotated file holds is reported as one the current file holds."""
    device = _device(tmp_path)
    _rotate(device, suffix, LOSSES, written=MORNING - timedelta(hours=1))

    (finding,) = _findings(_read(device))

    assert finding['subject'] == WAN_INTERFACE
    assert _utc(max(_losses_in(LOSSES))) in finding['state']


def test_losses_in_two_files_are_given_oldest_first(tmp_path: Path) -> None:
    device = _device(tmp_path)
    lines = LOSSES.splitlines(keepends=True)
    _rotate(device, '.1', ''.join(lines[:-6]), written=MORNING - timedelta(hours=1))
    _ = device.kernel_log.write_text(''.join(lines[-6:]))

    (finding,) = _findings(_read(device))

    times = re.findall(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', finding['state'])
    within = [loss for loss in _losses_in(LOSSES) if loss >= MORNING - gateway.CARRIER_WINDOW]
    assert times == [_utc(loss) for loss in within]


@pytest.mark.parametrize(
    'current',
    ['', _link_up(MORNING - timedelta(hours=2))],
    ids=['current-empty', 'current-starts-after-the-run-before'],
)
@pytest.mark.parametrize(
    'written',
    [timedelta(hours=3), gateway.CARRIER_WINDOW + timedelta(hours=1)],
    ids=['rotated-inside-the-window', 'rotated-before-it'],
)
def test_a_rotated_log_that_reaches_past_the_run_before_covers_a_current_one_that_does_not(
    tmp_path: Path, written: timedelta, current: str
) -> None:
    """Where the log starts is the earliest line of its files, so a device whose log just rotated is healthy."""
    device = _device(tmp_path)
    _ = device.kernel_log.write_text(current)
    _rotate(device, '.1', CLEAN, written=MORNING - written)

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_a_log_that_reaches_the_run_before_and_not_the_whole_window_is_no_finding(tmp_path: Path) -> None:
    """A rotation that keeps less than the window, and more than the time between two runs, leaves no time unread."""
    device = _device(tmp_path)
    _ = device.kernel_log.write_text(_link_up(LATEST_START - timedelta(minutes=1)))

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


@pytest.mark.parametrize(('suffix', 'log'), [('.bak', CLEAN), ('.5', '')], ids=['no-rotation', 'rotated-empty'])
def test_an_older_file_that_shows_no_earlier_start_covers_nothing(tmp_path: Path, suffix: str, log: str) -> None:
    device = _device(tmp_path)
    _start_the_kernel_log_after_the_run_before(device)
    _rotate(device, suffix, log, written=MORNING - gateway.CARRIER_WINDOW - timedelta(hours=1))

    (finding,) = _findings(_read(device))

    assert _utc(LATEST_START + timedelta(minutes=1)) in finding['state']


def test_a_loss_two_files_hold_is_given_once(tmp_path: Path) -> None:
    """A log rotated while it is read is read under both its names, and each of its losses is one all the same."""
    device = _device(tmp_path)
    _lose_carrier_within_the_window(device)
    _rotate(device, '.1', LOSSES, written=MORNING - timedelta(hours=1))

    (finding,) = _findings(_read(device))

    times = re.findall(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', finding['state'])
    assert times == [_utc(loss) for loss in _losses_in(LOSSES) if loss >= MORNING - gateway.CARRIER_WINDOW]


def _old_losses(count: int) -> str:
    """A log of `count` losses, all older than the window, from thirty days back on.

    Their stamps carry microseconds, which RFC 3339 allows and a syslog may
    write. A tagged stamp is then 35 bytes long, so no 4096-byte buffer of the
    first 35 ends at the end of a line.
    """
    start = MORNING - timedelta(days=30, microseconds=-123456)
    zone = ZoneInfo(DEVICE_ZONE)
    return ''.join(
        f'{(start + timedelta(minutes=5 * index)).astimezone(zone).isoformat()} '
        f'DMSE kernel: r8125: {WAN_INTERFACE}: link down\n'
        for index in range(count)
    )


#: Losses whose tagged stamps come to 136 kB: more than a pipe holds, which is
#: 64 KiB, and than `sed` holds back, which is 4096 bytes. A status written
#: beside the stamps rather than after them then lands inside one.
MANY = 3900


def test_a_log_of_many_old_losses_is_healthy(tmp_path: Path) -> None:
    """The stamps and the status of a file's reading stay apart, however many stamps there are."""
    device = _device(tmp_path)
    _ = device.kernel_log.write_text(_old_losses(MANY))

    reading = _read(device)

    assert (reading.status, reading.lines, reading.errors) == (0, [], '')


def test_a_rotated_log_cut_short_after_many_old_losses_is_quoted(tmp_path: Path) -> None:
    device = _device(tmp_path)
    _rotate(device, '.2.zst', _old_losses(2 * MANY), written=MORNING - timedelta(hours=1), kept=0.9)

    reading = _read(device)

    (finding,) = _findings(reading)
    assert finding['state'].startswith(f'zstd -cdf {device.kernel_log}.2.zst ')
    assert finding['state'].endswith('(exit 1)')
    assert reading.errors == ''


def test_a_stamp_the_shell_could_expand_is_read_as_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A first field of `*` is a time `date` cannot read, whatever the working directory holds."""
    device = _device(tmp_path)
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    (elsewhere / '2020-01-01').touch()
    monkeypatch.chdir(elsewhere)
    _ = device.kernel_log.write_text(f'* DMSE kernel: r8125: {WAN_INTERFACE}: link down\n')

    start, down = _findings(_read(device))

    assert down['state'].startswith('1 link down at times date cannot read')
    assert start['state'].endswith('starts with no time date can read')


def test_a_decompression_that_fails_is_quoted_with_its_exit_status(tmp_path: Path) -> None:
    """The log is not read, so a loss it holds cannot be reported, and the finding says why."""
    device = _device(tmp_path)
    _lose_carrier_within_the_window(device)
    _take_zstd_away(device)

    (finding,) = _findings(_read(device))

    assert finding['state'].startswith(f'zstd -cdf {device.kernel_log} ')
    assert NO_ZSTD in finding['state']
    assert finding['state'].endswith('(exit 127)')


def test_the_state_alone_leaves_a_loss_of_carrier_out(tmp_path: Path) -> None:
    """`--state` holds the device to its declaration, which a loss the kernel's log records is no departure from."""
    device = _device(tmp_path)
    _lose_carrier_within_the_window(device)

    reading = _read(device, '--state')

    assert (reading.status, reading.lines, reading.errors) == (0, [], '')


def test_the_state_alone_leaves_the_sony_list_out(tmp_path: Path) -> None:
    """`--state` holds the device to its declaration, which a source of the list that is away is no departure from."""
    device = _device(tmp_path)
    _lose_the_sony_list(device)

    reading = _read(device, '--state')

    assert (reading.status, reading.lines, reading.errors) == (0, [], '')


def test_a_link_down_on_another_port_is_not_the_wans(tmp_path: Path) -> None:
    device = _device(tmp_path)
    _ = device.kernel_log.write_text(LOSSES.replace(f' {WAN_INTERFACE}: ', ' eth9: '))

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])


def test_a_loss_whose_time_date_cannot_read_is_quoted(tmp_path: Path) -> None:
    """A stamp in another format places the loss nowhere in the window, so the finding quotes what `date` said of it."""
    device = _device(tmp_path)
    _ = device.kernel_log.write_text(f'{CLEAN}Dec  3 12:44:55 DMSE kernel: r8125: {WAN_INTERFACE}: link down\n')

    (finding,) = _findings(_read(device))

    assert (finding['subject'], finding['title']) == (WAN_INTERFACE, gateway.PLAYBOOKS.carrier)
    assert 'Dec' in finding['state']


def test_the_first_loss_whose_time_date_cannot_read_is_the_one_quoted(tmp_path: Path) -> None:
    device = _device(tmp_path)
    losses = ''.join(f'{day}  3 12:44:55 DMSE kernel: r8125: {WAN_INTERFACE}: link down\n' for day in ('Zed', 'Dec'))
    _ = device.kernel_log.write_text(CLEAN + losses)

    (finding,) = _findings(_read(device))

    assert '2 links down' in finding['state']
    assert 'Zed' in finding['state']


def test_an_offer_quotes_the_release_as_the_vendor_names_it_and_the_installed_one(tmp_path: Path) -> None:
    """The finding holds what a deferral copies, and what the device runs."""
    device = _device(tmp_path)
    _run_the_release_before(device)

    (finding,) = _findings(_read(device))

    assert RELEASE[0] in finding['state']
    assert RELEASE_BEFORE[1] in finding['state']


@pytest.mark.parametrize(
    ('deferred', 'reported'),
    [
        (RELEASE[0], False),
        (RELEASE_BEFORE[0], True),
        # A release that a pattern made of the entry would match, and one the entry starts with.
        (RELEASE[0].replace('.', 'x').replace('+', '.'), True),
        (RELEASE[0][:-1], True),
        (f'{RELEASE[0][:-1]}?', True),
    ],
    ids=['the-release', 'another-release', 'near-it', 'its-start', 'a-pattern'],
)
def test_a_deferred_release_alone_is_passed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deferred: str, reported: bool
) -> None:
    monkeypatch.setattr(gateway, 'DEFERRED', frozenset({deferred, 'v5.1.35+0000000'}))
    device = _device(tmp_path)
    _run_the_release_before(device)

    findings = _findings(_read(device))

    assert [finding['title'] for finding in findings] == ([gateway.PLAYBOOKS.offer] if reported else [])


def test_a_schedule_left_empty_is_none(tmp_path: Path) -> None:
    """YAML reads a key with no value as null, which is how the console says that it schedules no update."""
    device = _device(tmp_path)
    _rewriting('autoUpdate:\n  schedule: null\n', 'autoUpdate:\n  schedule:\n')(device)

    assert _read(device).lines == []


def test_the_release_read_is_the_latest_and_not_a_channels(tmp_path: Path) -> None:
    """The record describes a release once more for each channel, under the same keys a level deeper."""
    device = _device(tmp_path)
    latest, channel = (textwrap.indent(_RELEASE_RECORD, indent) for indent in ('  ', '    '))
    other = channel.replace(RELEASE[0], RELEASE_BEFORE[0]).replace(RELEASE[1], RELEASE_BEFORE[1])
    record = FIRMWARE_RECORD.replace(f'latest:\n{latest}latestByChannel:\n  release:\n{channel}', '')
    _ = device.firmware_record.write_text(f'latestByChannel:\n  release:\n{other}latest:\n{latest}{record}')

    assert _read(device).lines == []


@pytest.mark.parametrize(
    'reshape',
    [
        _rewriting('latest:\n', 'latest: &latest\n'),
        _rewriting(f'  version: {RELEASE[0]}\n', f'  version: >-\n    {RELEASE[0]}\n'),
        _rewriting(f'  version: {RELEASE[0]}\n', f"  version: '{RELEASE[0]}'\n"),
        _rewriting(f'  version: {RELEASE[0]}\n', f'  version: {RELEASE[0]}\n  version: {RELEASE[0]}\n'),
        _rewriting(f'  version: {RELEASE[0]}\n', f'  "version": {RELEASE[0]}\n'),
        _rewriting('  tags:\n', '  tags:\n   \tbuild: 1\n'),
        _rewriting('latest:\n', 'latest:\n  - a\n'),
        _rewriting('latest:\n', '---\nlatest:\n'),
    ],
    ids=['anchor', 'folded', 'quoted', 'key-twice', 'key-quoted', 'tab', 'list', 'second-document'],
)
def test_a_record_in_another_shape_is_unreadable_and_never_nothing_offered(
    tmp_path: Path, reshape: Callable[[_Device], None]
) -> None:
    """Each of these is YAML the reading does not read, or no YAML at all, and says so rather than guess.

    The record is the healthy one but for its shape, so a reading that passed
    over what it does not know would be silent, as it is where nothing is offered.
    """
    device = _device(tmp_path)
    reshape(device)

    findings = _findings(_read(device))

    assert [finding['title'] for finding in findings] == [gateway.PLAYBOOKS.offer_unread]


@pytest.mark.parametrize(
    'deviation',
    [
        _run_the_release_before,
        _empty_the_installed_release,
        _fetching_the_record_at(MORNING - timedelta(hours=73)),
        _rewriting('includeApplications: false', 'includeApplications: true'),
        # The token's line itself in a shape the reading refuses, and the token
        # where a value the reading takes was: folded under its key, beside it,
        # and in a list.
        _rewriting(f'token: {TOKEN}', f'"token": {TOKEN}'),
        _rewriting(f'token: {TOKEN}', TOKEN),
        _rewriting(f'token: {TOKEN}\n', f'token: >-\n{TOKEN}\n'),
        _rewriting(
            f'token: {TOKEN}\nchannels:\n  - release\nreleaseChannel: release\n', f'releaseChannel: >-\n  {TOKEN}\n'
        ),
        _rewriting('releaseChannel: release\n', f'releaseChannel: {{token: {TOKEN}}}\n'),
        _rewriting('  schedule: null\n', f'  schedule:\n    - token: {TOKEN}\n'),
        _rewriting('  schedule: null\n', f'  schedule:\n    token: {TOKEN}\n'),
        _rewriting('latest:\n', f'latest: {{token: {TOKEN}}}\nnext:\n'),
    ],
    ids=[
        'offer',
        'no-installed-release',
        'too-old',
        'setting',
        'key-quoted',
        'line-alone',
        'line-dedented',
        'folded',
        'flow',
        'list',
        'mapping',
        'latest-flow',
    ],
)
def test_no_finding_carries_the_consoles_token(tmp_path: Path, deviation: Callable[[_Device], None]) -> None:
    """The file the offer is read from holds a token, and the daily mail carries every finding whole."""
    device = _device(tmp_path)
    deviation(device)
    assert TOKEN in device.firmware_record.read_text()

    reading = _read(device)

    assert _findings(reading)
    assert TOKEN not in '\n'.join((*reading.lines, reading.errors))


def test_the_state_alone_leaves_an_offer_out(tmp_path: Path) -> None:
    """An offer is no departure from the declaration, and neither is a record too old to say what is offered."""
    device = _device(tmp_path)
    _run_the_release_before(device)
    _fetching_the_record_at(MORNING - timedelta(hours=73))(device)

    reading = _read(device, '--state')

    assert (reading.status, reading.lines, reading.errors) == (0, [], '')


@pytest.mark.parametrize(
    'deviation',
    [
        _rewriting('  schedule: null', '  schedule: daily'),
        _remove_the_consoles_record,
        _empty_the_consoles_record,
    ],
    ids=['setting', 'no-console-record', 'console-record-empty'],
)
def test_the_state_alone_holds_the_consoles_update_settings(
    tmp_path: Path, deviation: Callable[[_Device], None]
) -> None:
    """The settings are declared, so one that moved is a finding of `--state` too, and so is a record with none to read."""
    device = _device(tmp_path)
    deviation(device)

    assert len(_findings(_read(device, '--state'))) == 1
