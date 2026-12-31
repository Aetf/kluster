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
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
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


# -- What each state of the device is read as -----------------------------------------


def _losses_in(log: str) -> list[datetime]:
    """The time of each `link down` in `log`, read by its RFC 3339 stamp."""
    return [datetime.fromisoformat(line.split(' ', 1)[0]) for line in log.splitlines() if line.endswith(' link down')]


def _utc(at: datetime) -> str:
    """`at` as a finding gives a time."""
    return at.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


#: The last loss of the recorded day, and every one inside the daily run's window.
LAST_LOSS = max(_losses_in(LOSSES))
IN_THE_WINDOW = [loss for loss in _losses_in(LOSSES) if loss >= MORNING - gateway.CARRIER_WINDOW]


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


@dataclass(frozen=True)
class _State:
    """One thing about the device that is not as `_device` leaves it, and what the reading says of it.

    `parts` are the parts of the device it changes, a word each, so that two
    states with no part in common stand on one device without touching each
    other. `findings` are the subject and the playbook of each finding, none
    for a state that is healthy, and `says` checks their words.
    """

    name: str
    parts: str
    arrange: Callable[[_Device], None]
    findings: Sequence[tuple[str, str]] = ()
    says: Callable[[_Device, Sequence[str]], None] = lambda _device, _said: None


def _words(*words: str) -> Callable[[_Device, Sequence[str]], None]:
    """Every finding of the state holds each of `words`."""

    def check(_: _Device, said: Sequence[str]) -> None:
        for state in said:
            for word in words:
                assert word in state

    return check


def _exactly(state: str) -> Callable[[_Device, Sequence[str]], None]:
    def check(_: _Device, said: Sequence[str]) -> None:
        assert list(said) == [state]

    return check


def _times(losses: Sequence[datetime]) -> Callable[[_Device, Sequence[str]], None]:
    """The one finding gives the times of `losses`, in UTC and in that order, and no other."""

    def check(_: _Device, said: Sequence[str]) -> None:
        (state,) = said
        assert re.findall(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', state) == [_utc(loss) for loss in losses]

    return check


def _all(*arrangements: Callable[[_Device], None]) -> Callable[[_Device], None]:
    def arrange(device: _Device) -> None:
        for one in arrangements:
            one(device)

    return arrange


def _machine_states() -> Iterator[_State]:
    """The machines, and the ports the bridged ones are attached by."""
    title = gateway.PLAYBOOKS.port

    yield _State(
        'a machine stopped', 'machines', _stop_a_machine, [(RESOLVERS[-1].unit_name, gateway.PLAYBOOKS.machine)]
    )

    # A firmware update that does not carry `/etc` across takes the machines'
    # settings files with it, and nothing starts a machine whose settings are
    # gone. The reading's list is the declaration's, rendered into it, so it
    # reports every one; a list read off `/etc/systemd/nspawn` would report
    # nothing at the moment it matters. The proxy is not asked for the list of
    # Sony's names while it is down.
    def stop_every_machine(device: _Device) -> None:
        for unit in MACHINE_UNITS:
            device.systemd.stop(unit)

    yield _State(
        'every machine down',
        'machines member sony-list',
        stop_every_machine,
        [(unit, gateway.PLAYBOOKS.machine) for unit in MACHINE_UNITS],
    )

    # A port is quoted as the device names it, which is not always
    # `vb-<machine>`: nspawn shortens a name longer than an interface name may
    # be, so the reading finds the port from the machine's own end of the pair,
    # and the operator reaches it by the name the finding quotes. Beside it are
    # the bridge declared and the master the device reports, where it does.
    yield _State(
        'a port with a shortened name off every bridge',
        'machines',
        _detach_a_port,
        [(SHORTENED, title)],
        _words(port_name(SHORTENED), str(BRIDGED[SHORTENED])),
    )
    yield _State(
        'a port on another bridge',
        'machines',
        _move_a_port_to_another_bridge,
        [(WHOLE, title)],
        _words(port_name(WHOLE), str(BRIDGED[WHOLE]), 'br0'),
    )
    yield _State(
        "a running machine's end of the pair names no port",
        'machines',
        lambda device: (device.netns / LEADERS[WHOLE]).unlink(),
        [(WHOLE, title)],
        _words('Device "host0" does not exist.'),
    )

    def warn_first(device: _Device) -> None:
        _ = (device.netns / f'{LEADERS[WHOLE]}.warn').write_text("nsenter: a warning of the tool's own\n")

    yield _State("a warning on stderr ahead of a namespace's answer", 'machines', warn_first)

    def stop_between_the_questions(device: _Device) -> None:
        _ = (device.gone / WHOLE).write_text('')

    yield _State(
        'a machine whose unit read active, and which machined no longer knows',
        'machines',
        stop_between_the_questions,
        [(WHOLE, title)],
        _words(f"No machine '{WHOLE}' known"),
    )

    def leave_a_port_unlisted(device: _Device) -> None:
        device.ports[WHOLE].listed = False
        _write_ports(device)

    yield _State(
        'a port the device does not list',
        'machines',
        leave_a_port_unlisted,
        [(WHOLE, title)],
        lambda device, said: _words(str(device.ports[WHOLE].index))(device, said),
    )

    # What `ip` said separates a listing that failed from a port the listing did not hold.
    refusal = 'Cannot send link request: Operation not permitted'

    def fail_the_listing(device: _Device) -> None:
        _ = device.links_fail.write_text(f'{refusal}\n')

    yield _State(
        "the device's links cannot be listed",
        'machines',
        fail_the_listing,
        [(machine, title) for machine in BRIDGED],
        _words(refusal),
    )

    member = conventions.gateway.OVERLAY.name
    yield _State(
        'the overlay member offline',
        'member',
        _take_the_member_offline,
        [(member, gateway.PLAYBOOKS.overlay)],
        _exactly(f'zerotier-cli info: {OFFLINE}'),
    )

    # `TUNNELED` is a member that reaches its roots over the TCP relay.
    def relay(device: _Device) -> None:
        _ = device.member.write_text(TUNNELED)

    yield _State('the overlay member on the relay', 'member', relay)


def _unit_states() -> Iterator[_State]:
    unit, title = gateway.access.CONVERGER_UNIT, gateway.PLAYBOOKS.unit
    yield _State(
        'the boot chain failed',
        'boot-chain',
        _fail_the_boot_chain,
        [(persistence.UDM_BOOT_UNIT, gateway.PLAYBOOKS.boot_chain)],
    )
    yield _State('a unit disabled', 'watchdog', _disable_a_unit, [(nspawn.WATCHDOG_UNIT, title)])
    yield _State('a unit not active', 'converger', _stop_a_unit, [(unit, title)])

    cache = [(f'{persistence.PACKAGES_SCRIPT} --check', gateway.PLAYBOOKS.packages)]

    def refuse_the_cache(device: _Device) -> None:
        _ = device.check_fails.write_text('packages: first reason\npackages: second reason\n')

    yield _State('a package not cached', 'packages', _leave_a_member_uncached, cache)
    yield _State(
        'the package script refuses for two reasons',
        'packages',
        refuse_the_cache,
        cache,
        _exactly('first reason; second reason'),
    )


def _routing_states() -> Iterator[_State]:
    finding = [(str(PEER), gateway.PLAYBOOKS.routing)]

    def answering(change: Callable[[dict[str, dict[str, object]]], object]) -> Callable[[_Device], None]:
        def arrange(device: _Device) -> None:
            recorded = _recorded()
            _ = change(recorded)
            _ = device.neighbor.write_text(_answering(recorded))

        return arrange

    yield _State('no vtysh', 'routing', _remove_vtysh, finding)
    # The answer the gateway gives with no BGP configuration on the site, which the cure starts from.
    yield _State(
        'no daemon of the suite',
        'routing',
        _stop_the_suite,
        finding,
        _exactly(f'{gateway.VTYSH} answered {NO_SUITE} (exit 1)'),
    )

    # Whether `vtysh` exits non-zero on that answer was not read on the gateway, so neither is assumed.
    def drop_the_neighbor_and_exit(device: _Device) -> None:
        _drop_the_neighbor(device)
        _ = Path(f'{device.neighbor}.status').write_text('1')

    yield _State('no such neighbor', 'routing', _drop_the_neighbor, finding)
    yield _State('no such neighbor, and vtysh exits 1', 'routing', drop_the_neighbor_and_exit, finding)
    at_another = _exactly(f'neighbor at remote AS {conventions.CLUSTER_ASN + 1}, not {conventions.CLUSTER_ASN}')
    yield _State('the peer at another AS', 'routing', _peer_at_another_as, finding, at_another)
    # The daemon holding the declared peer is the reading: the session is down until the worker peers.
    # `Idle` is the recorded answer itself.
    for state in ('Connect', 'Active', 'Established'):
        yield _State(
            f'the session {state}',
            'routing',
            answering(lambda recorded, state=state: recorded[str(PEER)].update(bgpState=state)),
        )

    # The peer's remote AS is its own object's key, whatever an object nested ahead of it says.
    def nested(inside: int, own: int) -> Callable[[_Device], None]:
        return answering(
            lambda recorded: recorded.update(
                {str(PEER): {'nested': {'remoteAs': inside}, **recorded[str(PEER)], 'remoteAs': own}}
            )
        )

    declared, other = conventions.CLUSTER_ASN, conventions.CLUSTER_ASN + 1
    yield _State('another AS in an object nested in the peer', 'routing', nested(other, declared))
    yield _State(
        'the peer at another AS, the declared one in an object nested in it',
        'routing',
        nested(declared, other),
        finding,
        at_another,
    )
    yield _State(
        'a peer with no remote AS', 'routing', answering(lambda recorded: recorded[str(PEER)].pop('remoteAs')), finding
    )
    yield _State(
        'an answer about another peer',
        'routing',
        answering(lambda recorded: recorded.update({'192.0.2.99': recorded.pop(str(PEER))})),
        finding,
        _exactly('the BGP daemon holds no such neighbor'),
    )


def _base_states() -> Iterator[_State]:
    title = gateway.PLAYBOOKS.base

    def quoting(read: str) -> Callable[[_Device, Sequence[str]], None]:
        """The finding quotes what was read on the device's terms: its own path, with the stand-in's tree taken off it."""

        def check(device: _Device, said: Sequence[str]) -> None:
            (state,) = said
            assert read in state
            assert str(device.root) not in state

        return check

    yield _State(
        'another Debian release',
        'debian',
        _move_the_debian_release,
        [('/etc/debian_version', title)],
        quoting(f'{int(gateway.DEVICE_BASE.debian_release) + 1}.1'),
    )

    # The base is the major release, which is what the dash pin follows.
    def take_a_point_release(device: _Device) -> None:
        _ = (device.root / 'etc' / 'debian_version').write_text(f'{gateway.DEVICE_BASE.debian_release}.12\n')

    yield _State('a point release of the declared Debian release', 'debian', take_a_point_release)
    # The suite runs the device's scripts under the package's own build, so a
    # revision that adds a patch moves what they may say though the upstream
    # release and the Debian release stay where they were.
    yield _State('a revision of dash', 'dash', _revise_dash, [('dash', title)], quoting(DASH_REVISION))
    yield _State('no dash package', 'dash', lambda device: device.dash_version.unlink(), [('dash', title)])
    yield _State('another /bin/sh', 'sh', _replace_bin_sh, [('/bin/sh', title)], quoting(_another_shell()))
    yield _State(
        'systemd across the release terminate changes at',
        'systemd',
        _move_systemd_across_the_terminate_release,
        [('systemd', title)],
    )

    # An answer that cannot be placed on either side of the release is not taken for the declared side.
    def name_no_release(device: _Device) -> None:
        _ = device.systemd_release.write_text('unknown')

    yield _State('a systemctl that names no release', 'systemd', name_no_release, [('systemd', title)])
    yield _State('no python3', 'python', _remove_python3, [(gateway.PYTHON, title)])
    yield _State('an old python3', 'python', _downgrade_python3, [(gateway.PYTHON, title)])


def _networkd_states() -> Iterator[_State]:
    title = gateway.PLAYBOOKS.networkd
    earlier, later = f'0{nspawn.NETWORKD_DROPIN}', f'9{nspawn.NETWORKD_DROPIN}'
    assert earlier < nspawn.NETWORKD_DROPIN < later

    def assigning(dropin: str, assignment: str) -> Callable[[_Device], None]:
        def arrange(device: _Device) -> None:
            _ = (device.etc_networkd / dropin).write_text(f'[{nspawn.NETWORKD_SECTION}]\n{assignment}\n')

        return arrange

    for family in RULE_FAMILIES:
        yield _State(
            f'the main rule of ip -{family} gone',
            f'rules-{family}',
            _losing_the_main_rule(family),
            [(f'ip -{family} rule', title)],
        )
    yield _State("networkd manages a machine's port", 'links', _let_networkd_manage_a_port, [(PORT, title)])
    # Drop-ins apply in name order and the last assignment wins, so only a later file can undo the declared one.
    yield _State('an option on in a later drop-in', 'options', assigning(later, f'{GUARDED}=yes'), [(GUARDED, title)])
    yield _State('an option on in an earlier drop-in', 'options', assigning(earlier, f'{GUARDED}=yes'))

    # A boolean has more spellings than `yes`, and the finding says what networkd is left with.
    def left_on(_: _Device, said: Sequence[str]) -> None:
        (state,) = said
        assert state.startswith('reads yes')

    yield _State(
        'an option on in another spelling', 'options', assigning(later, f'{GUARDED}=on'), [(GUARDED, title)], left_on
    )
    # networkd ignores an assignment that does not parse as a boolean, an empty one included, so the declared
    # value stays in force, and a finding would name an exposure networkd does not have.
    yield _State('an option emptied', 'options', assigning(later, f'{GUARDED}='))
    yield _State('an option that does not parse', 'options', assigning(later, f'{GUARDED}=maybe'))
    # A firmware update that does not carry `/etc` across takes the drop-in, and every option is back at its default.
    yield _State(
        'no networkd configuration on disk',
        'options',
        lambda device: (device.etc_networkd / nspawn.NETWORKD_DROPIN).unlink(),
        [(option, title) for option in nspawn.FOREIGN_MANAGEMENT],
    )


def _lease_states() -> Iterator[_State]:
    """The PD lease, and the bridges held against it, but for what the public records are read against too (`_uplink_states`)."""
    title, length = gateway.PLAYBOOKS.lease, gateway.PLAYBOOKS.prefix_len
    held = DELEGATED[BRIDGE]

    def of_the_length(prefix: str) -> Callable[[_Device, Sequence[str]], None]:
        return _words(prefix, f'/{conventions.DELEGATED_PREFIX_LEN}')

    for prefix in ('2001:db8:83:1700::/56', '2001:db8:83:1713::/64'):
        yield _State(
            f"a bridge's prefix {prefix}",
            'lease',
            _change_prefix_length(prefix, bridge=BRIDGE),
            [(BRIDGE, length)],
            of_the_length(prefix),
        )
    yield _State(
        'every prefix of another length',
        'lease',
        _change_prefix_length('2001:db8:83:1700::/56'),
        [(bridge, length) for bridge in DELEGATED],
        of_the_length('2001:db8:83:1700::/56'),
    )
    yield _State('no lease', 'lease', _remove_the_lease, [(bridge, title) for bridge in DELEGATED])
    yield _State('no lease line for a bridge', 'lease', _drop_the_bridges_lease_line, [(BRIDGE, title)])
    yield _State('two lease lines for a bridge', 'lease', _duplicate_the_bridges_lease_line(), [(BRIDGE, title)])
    yield _State(
        'two lease lines for a bridge, one of another length',
        'lease',
        _duplicate_the_bridges_lease_line('2001:db8:83:1700::/56', '2001:db8:83:1713::/64'),
        [(BRIDGE, title)],
    )
    yield _State(
        "another /64 in a bridge's lease line",
        'lease',
        _name_another_subnet_in_the_lease,
        [(BRIDGE, title)],
        _exactly(
            f'holds {_gateway_address(held)}/{held.prefixlen} fd1a:665f:8bcb:70::1/64, '
            f'not {_gateway_address(RENUMBERED_SUBNET)}/{RENUMBERED_SUBNET.prefixlen}'
        ),
    )

    def quoted_whole(device: _Device, said: Sequence[str]) -> None:
        (line,) = (line for line in device.leases.read_text().splitlines() if f' {BRIDGE} ' in line)
        assert list(said) == [f"{device.leases} reads '{line}', which is not a valid PD lease line"]

    yield _State(
        'a lease line with a field too many',
        'lease',
        _misshape_the_bridges_lease_line,
        [(BRIDGE, title)],
        quoted_whole,
    )
    for name, index, value in (
        ('no prefix', 2, 'not-a-prefix'),
        ('a prefix past 128', 2, '2001:db8::/129'),
        ('a prefix longer than its /64', 2, '2001:db8:83:1713::/80'),
        ('host bits in the prefix, at its boundary', 2, '2001:db8:83:1713::/60'),
        ('host bits in the prefix, low', 2, '2001:db8:83:1710::1/60'),
        ('a /64 outside the prefix, beside it', 2, '2001:db8:83:1720::/60'),
        ('a /64 outside the prefix, far off', 2, '2001:db8:9999::/60'),
        ('a subnet that is no /64', 3, '2001:db8:83:1713::/80'),
        ('host bits in the subnet', 3, '2001:db8:83:1713::1/64'),
        ('a lifetime that is no number', 4, 'soon'),
    ):
        yield _State(
            f'a lease line with {name}', 'lease', _rewrite_bridges_lease_field(index, value), [(BRIDGE, title)]
        )

    # The lifetimes move on every renewal, so the reading holds a line's shape and its /64, never its lifetimes.
    def renew(device: _Device) -> None:
        _ = device.leases.write_text(LEASE.replace('1794796588156', '1794796590000'))

    yield _State('the lease renewed with the same prefix', 'lease', renew)


def _uplink_states() -> Iterator[_State]:
    """The public records, held against the port's address and against the bridges' own."""
    title, lease = gateway.PLAYBOOKS.uplink, gateway.PLAYBOOKS.lease
    front = [(FRONT, title)]
    host = invented_hosts.SSH_HOSTS[0].name

    def publishing(rtype: str, answer: str) -> Callable[[_Device], None]:
        def arrange(device: _Device) -> None:
            _ = (device.published / f'{FRONT}.{rtype}').write_text(answer)

        return arrange

    def holding(addresses: str) -> Callable[[_Device], None]:
        def arrange(device: _Device) -> None:
            _ = (device.addresses / BRIDGE).write_text(addresses)

        return arrange

    def held(subnet: str, *, flags: str = '', valid: int = 99999, preferred: int = 99999) -> str:
        return (
            f'9: {BRIDGE}    inet6 {subnet} scope global {flags}dynamic noprefixroute \\       '
            f'valid_lft {valid}sec preferred_lft {preferred}sec\n'
        )

    yield _State('an A record at another address', 'uplink', _lease_another_address, front)

    # Each name is held to the port by its own record: one name's passing record does not answer for another's.
    def move_a_host(device: _Device) -> None:
        _ = (device.published / f'{host}.A').write_text(_answered(FORMER_ADDRESS, rtype='A', name=host))

    yield _State("a host's A record at another address", 'uplink', move_a_host, [(host, title)], _words(FORMER_ADDRESS))
    yield _State('no A record', 'uplink', _publish_no_address, front)
    yield _State('a second A record', 'uplink', _publish_a_second_address, front)

    # A failure and a record that is gone send whoever reads the finding to different places.
    def failing(_: _Device, said: Sequence[str]) -> None:
        (state,) = said
        assert 'SERVFAIL' in state
        assert 'no address' not in state

    yield _State('a resolver that fails on the A record', 'uplink', _fail_at_the_public_resolver, front, failing)
    yield _State('another AAAA record', 'uplink', _publish_wrong_aaaa, front)
    yield _State('no AAAA record', 'uplink', _publish_no_aaaa, front)
    yield _State('a second AAAA record', 'uplink', _publish_a_second_aaaa, front)
    yield _State('a resolver that fails on the AAAA record', 'uplink', _fail_aaaa_at_the_public_resolver, front)
    yield _State(
        'both records at another address',
        'uplink',
        _all(_lease_another_address, _publish_wrong_aaaa),
        front,
        _words(FORMER_ADDRESS, FORMER_V6),
    )
    yield _State('no public resolver', 'uplink', _lose_the_public_resolver, [(name, title) for name in PUBLIC_NAMES])
    # `dig` writes of a try that timed out among its answers, and exits 0 once the next one is answered.
    yield _State(
        'an answer after a retry',
        'uplink',
        publishing(
            'A',
            f';; communications error to {gateway.PUBLIC_RESOLVER}#53: timed out\n{_answered(WAN_ADDRESS, rtype="A")}',
        ),
    )

    # Of the addresses a bridge holds, the record is read against the preferred global one of the longest
    # preferred lifetime, in whichever spelling, whatever a flagged one's lifetimes are.
    yield _State(
        'addresses beside the preferred one, and the record spelled out',
        'uplink',
        _all(
            holding(
                held('2001:db8:83:1700::1/64', flags='deprecated ')
                + held('2001:db8:83:1701::1/64', flags='tentative ')
                + held('2001:db8:83:1702::1/64', flags='dadfailed ')
                + held('2001:db8:83:1703::1/64', preferred=300)
                + _holding(BRIDGE, DELEGATED[BRIDGE])
            ),
            publishing('AAAA', _answered(IPv6Address(_expected_v6(CLUSTER_UPLINK)).exploded, rtype='AAAA')),
        ),
    )
    # With no address to prefer, none is due, and a record still published is one too many.
    own = f'{_gateway_address(DELEGATED[BRIDGE])}/{DELEGATED[BRIDGE].prefixlen}'
    alone = {
        'deprecated': held(own, flags='deprecated '),
        'tentative': held(own, flags='tentative '),
        'dadfailed': held(own, flags='dadfailed '),
        'past its preferred lifetime': held(own, preferred=0),
    }
    for name, addresses in alone.items():
        yield _State(f"a bridge's one address {name}", 'uplink', holding(addresses), front)
    yield _State(
        "a bridge's one address deprecated, and no AAAA record",
        'uplink',
        _all(holding(alone['deprecated']), _publish_no_aaaa),
    )
    ula = holding(_addresses(BRIDGE, 'fd1a:665f:8bcb:70::1/64'))
    yield _State('a bridge with its ULA alone', 'uplink lease', ula, [(BRIDGE, lease), *front])
    yield _State(
        'a bridge with its ULA alone, and no AAAA record',
        'uplink lease',
        _all(ula, _publish_no_aaaa),
        [(BRIDGE, lease)],
    )
    yield _State(
        'a bridge the device does not have',
        'uplink lease',
        _take_the_bridge_away,
        [(BRIDGE, lease)],
        _words(f'Device "{BRIDGE}" does not exist.'),
    )

    subnet = DELEGATED[BRIDGE]
    yield _State(
        'the lease and the bridge spelled out',
        'uplink lease',
        _all(
            _rewrite_bridges_lease_field(3, f'{subnet.network_address.exploded}/64'),
            holding(_addresses(BRIDGE, f'{_gateway_address(subnet).exploded}/64', 'fd1a:665f:8bcb:70::1/64')),
        ),
    )
    # What the ISP and the firmware do in the course of things.
    yield _State('every network on a new prefix', 'uplink lease', _rotate_the_prefix)
    yield _State('a bridge numbered anew', 'uplink lease', _renumber_the_bridge)
    yield _State('every network on its old prefix and its new one', 'uplink lease', _overlap_the_rotation)


def _database_states() -> Iterator[_State]:
    title = gateway.PLAYBOOKS.upnp
    warning = 'could not change directory to "/root": Permission denied'

    def warn(device: _Device) -> None:
        _ = device.psql_warns.write_text(f'{warning}\n')

    yield _State(
        'the server LAN opted out of UPnP', 'upnp', _opt_the_server_lan_out, [(str(conventions.SERVER_LAN.v4), title)]
    )
    yield _State(
        'another network opted in to UPnP', 'upnp', _opt_another_network_in, [(str(conventions.IOT_VLAN.v4), title)]
    )
    # A client that answers and warns is an answer: its warning is no network.
    yield _State('a database client that warns and answers', 'upnp', warn)

    def every_line(_: _Device, said: Sequence[str]) -> None:
        (state,) = said
        assert warning.partition(':')[0] in state
        assert '.s.PGSQL.5434" failed: No such file or directory' in state
        assert state.endswith('(exit 2)')

    yield _State(
        'a database that does not answer',
        'upnp',
        _all(_stop_the_controller_database, warn),
        [('networkconf', title)],
        every_line,
    )
    yield _State(
        "the list of Sony's names not served",
        'sony-list',
        _lose_the_sony_list,
        [('sony-list', gateway.PLAYBOOKS.sony_list)],
    )


def _carrier_states() -> Iterator[_State]:
    """The kernel's log, and the files rotated out of it."""
    finding = [(WAN_INTERFACE, gateway.PLAYBOOKS.carrier)]
    an_hour_ago = MORNING - timedelta(hours=1)

    def logging(log: str) -> Callable[[_Device], None]:
        def arrange(device: _Device) -> None:
            _ = device.kernel_log.write_text(log)

        return arrange

    def rotated(suffix: str, log: str, written: datetime, kept: float = 1) -> Callable[[_Device], None]:
        return lambda device: _rotate(device, suffix, log, written=written, kept=kept)

    def reading_at(now: datetime) -> Callable[[_Device], None]:
        return _all(_lose_carrier_within_the_window, lambda device: _move_the_clock(device, now))

    assert IN_THE_WINDOW
    assert _losses_in(LOSSES) != IN_THE_WINDOW
    yield _State(
        'carrier lost within the window and before it',
        'log',
        _lose_carrier_within_the_window,
        finding,
        _times(IN_THE_WINDOW),
    )
    # The timer's greatest spacing leaves no time unread, nor do two of them, which is one run lost between.
    for name, runs in (('the next run', 1), ('the run after one that was lost', 2)):
        yield _State(
            f'carrier lost just after a daily run, read by {name}',
            'log offer updates',
            reading_at(LAST_LOSS - timedelta(seconds=1) + runs * gateway.CHECK_SPACING),
            finding,
            _words(_utc(LAST_LOSS)),
        )
    yield _State(
        'carrier lost before the window',
        'log offer updates',
        reading_at(LAST_LOSS + gateway.CARRIER_WINDOW + timedelta(minutes=1)),
    )
    # The window can straddle a rotation.
    for suffix in ('.1', '.2.zst', '-20261204'):
        yield _State(
            f'carrier lost in the log rotated to {suffix}',
            'log',
            rotated(suffix, LOSSES, an_hour_ago),
            finding,
            _words(_utc(LAST_LOSS)),
        )
    lines = LOSSES.splitlines(keepends=True)
    yield _State(
        'carrier lost in two files, given oldest first',
        'log',
        _all(rotated('.1', ''.join(lines[:-6]), an_hour_ago), logging(''.join(lines[-6:]))),
        finding,
        _times(IN_THE_WINDOW),
    )
    # A log rotated while it is read is read under both its names.
    yield _State(
        'a loss two files hold, given once',
        'log',
        _all(_lose_carrier_within_the_window, rotated('.1', LOSSES, an_hour_ago)),
        finding,
        _times(IN_THE_WINDOW),
    )
    yield _State("another port's losses", 'log', logging(LOSSES.replace(f' {WAN_INTERFACE}: ', ' eth9: ')))

    # Where the log starts is the earliest line of its files, so a device whose log just rotated is healthy.
    late = _link_up(MORNING - timedelta(hours=2))
    for current, log in (('an empty log', ''), ('a log that starts after the run before', late)):
        for when, ago in (('inside the window', timedelta(hours=3)), ('before it', gateway.CARRIER_WINDOW)):
            yield _State(
                f'{current}, beside one rotated {when}',
                'log',
                _all(logging(log), rotated('.1', CLEAN, MORNING - ago - timedelta(hours=1))),
            )
    # A rotation that keeps less than the window, and more than the time between two runs, leaves no time unread.
    yield _State(
        'a log that reaches the run before and not the whole window',
        'log',
        logging(_link_up(LATEST_START - timedelta(minutes=1))),
    )
    starts = _words(_utc(LATEST_START + timedelta(minutes=1)))
    yield _State(
        'a log that starts after the run before', 'log', _start_the_kernel_log_after_the_run_before, finding, starts
    )
    older = MORNING - gateway.CARRIER_WINDOW - timedelta(hours=1)
    for name, suffix, log in (('no rotation of it', '.bak', CLEAN), ('empty', '.5', '')):
        yield _State(
            f'a log that starts after the run before, beside an older file that is {name}',
            'log',
            _all(_start_the_kernel_log_after_the_run_before, rotated(suffix, log, older)),
            finding,
            starts,
        )
    yield _State('no log', 'log', _remove_the_kernel_log, finding)
    yield _State('an empty log', 'log', _empty_the_kernel_log, finding)

    # A file that is not read cannot say what it holds, so the finding says why it was not.
    def undecompressed(suffix: str, status: int, word: str = '') -> Callable[[_Device, Sequence[str]], None]:
        def check(device: _Device, said: Sequence[str]) -> None:
            (state,) = said
            assert state.startswith(f'zstd -cdf {device.kernel_log}{suffix} ')
            assert word in state
            assert state.endswith(f'(exit {status})')

        return check

    yield _State(
        'no zstd',
        'log',
        _all(_lose_carrier_within_the_window, _take_zstd_away),
        finding,
        undecompressed('', 127, NO_ZSTD),
    )
    yield _State('a rotated log cut short', 'log', _truncate_a_rotated_log, finding, undecompressed('.2.zst', 1))
    yield _State('a rotated log in another form', 'log', _compress_a_rotated_log_in_another_form, finding)
    # The stamps and the status of a file's reading stay apart, however many stamps there are.
    yield _State('a log of many losses before the window', 'log', logging(_old_losses(MANY)))
    yield _State(
        'a rotated log cut short after many losses before the window',
        'log',
        rotated('.2.zst', _old_losses(2 * MANY), an_hour_ago, kept=0.9),
        finding,
        undecompressed('.2.zst', 1),
    )

    # A stamp in another format places a loss nowhere in the window, so the finding quotes what `date` said of it.
    def unstamped(*days: str) -> str:
        return CLEAN + ''.join(f'{day}  3 12:44:55 DMSE kernel: r8125: {WAN_INTERFACE}: link down\n' for day in days)

    yield _State('a loss whose time date cannot read', 'log', logging(unstamped('Dec')), finding, _words('Dec'))
    yield _State(
        'two losses whose times date cannot read',
        'log',
        logging(unstamped('Zed', 'Dec')),
        finding,
        _words('2 links down', 'Zed'),
    )


def _console_states() -> Iterator[_State]:
    """The console's record of its last check for a release, and its update settings, which are in the same file."""
    both = 'offer updates'
    offered = [('unifi-os', gateway.PLAYBOOKS.offer)]
    unread = [('unifi-os', gateway.PLAYBOOKS.offer_unread)]
    settings = [('console-updates', gateway.PLAYBOOKS.updates)]
    version, build = f'  version: {RELEASE[0]}\n', f'ubnt_version: {RELEASE[1]}'
    fetched = f'cachedAt: {_milliseconds(FETCHED)}'
    token = f'token: {TOKEN}'

    # The finding holds what a deferral copies, and what the device runs.
    yield _State('a release offered', 'offer', _run_the_release_before, offered, _words(RELEASE[0], RELEASE_BEFORE[1]))
    yield _State('no installed release', 'offer', _empty_the_installed_release, unread)
    yield _State('no record', both, _remove_the_consoles_record, unread)
    yield _State('an empty record', both, _empty_the_consoles_record, unread)
    yield _State('no offered release', 'offer', _rewriting(version, ''), unread)
    yield _State('an empty build', 'offer', _rewriting(build, 'ubnt_version:'), unread)
    yield _State('no time of the last fetch', 'offer', _rewriting(f'  {fetched}\n', ''), unread)
    yield _State('a time of the last fetch that is no number', 'offer', _rewriting(fetched, 'cachedAt: never'), unread)
    yield _State('a record too old', 'offer', _fetching_the_record_at(MORNING - timedelta(hours=73)), unread)
    yield _State('a record ahead of the clock', 'offer', _fetching_the_record_at(MORNING + timedelta(hours=2)), unread)

    # The record describes a release once more for each channel, under the same keys a level deeper.
    def name_another_release_under_a_channel(device: _Device) -> None:
        latest, channel = (textwrap.indent(_RELEASE_RECORD, indent) for indent in ('  ', '    '))
        other = channel.replace(RELEASE[0], RELEASE_BEFORE[0]).replace(RELEASE[1], RELEASE_BEFORE[1])
        record = FIRMWARE_RECORD.replace(f'latest:\n{latest}latestByChannel:\n  release:\n{channel}', '')
        _ = device.firmware_record.write_text(f'latestByChannel:\n  release:\n{other}latest:\n{latest}{record}')

    yield _State('another release under a channel, ahead of the latest', both, name_another_release_under_a_channel)

    # Each of these is YAML the reading does not read, or no YAML at all, and it says so rather than guess. The
    # record is the healthy one but for its shape, so a reading that passed over what it does not know would be
    # silent, as it is where nothing is offered.
    for name, old, new in (
        ('an anchor', 'latest:\n', 'latest: &latest\n'),
        ('a folded release', version, f'  version: >-\n    {RELEASE[0]}\n'),
        ('a quoted release', version, f"  version: '{RELEASE[0]}'\n"),
        ('a key twice', version, version * 2),
        ('a quoted key', version, f'  "version": {RELEASE[0]}\n'),
        ('a tab', '  tags:\n', '  tags:\n   \tbuild: 1\n'),
        ('a list', 'latest:\n', 'latest:\n  - a\n'),
        ('a second document', 'latest:\n', '---\nlatest:\n'),
    ):
        yield _State(f'a record with {name}', both, _rewriting(old, new), unread)

    for name, old, new in (
        ('on another channel', 'releaseChannel: release', 'releaseChannel: beta'),
        ('with no channel', 'releaseChannel: release\n', ''),
        ('scheduled', '  schedule: null', "  schedule: '0 3 * * *'"),
        ('scheduled as a mapping', '  schedule: null', '  schedule:\n    hour: 3'),
        ('of the applications too', 'includeApplications: false', 'includeApplications: true'),
    ):
        yield _State(f'updates {name}', 'updates', _rewriting(old, new), settings)
    # YAML reads a key with no value as null.
    yield _State(
        'a schedule left empty', 'updates', _rewriting('autoUpdate:\n  schedule: null\n', 'autoUpdate:\n  schedule:\n')
    )

    # The token's line itself in a shape the reading refuses, and the token where a value the reading takes was:
    # folded under its key, beside it, and in a list. That no finding carries it is held of every state
    # (`test_each_state_of_the_device_is_read_as_what_it_is`).
    for name, old, new, findings in (
        ('under a quoted key', token, f'"{token.replace(":", chr(34) + ":")}', unread),
        ('on a line alone', token, TOKEN, unread),
        ('folded and not indented', f'{token}\n', f'token: >-\n{TOKEN}\n', unread),
        (
            'folded as the channel',
            f'{token}\nchannels:\n  - release\nreleaseChannel: release\n',
            f'releaseChannel: >-\n  {TOKEN}\n',
            settings,
        ),
        ('in a mapping as the channel', 'releaseChannel: release\n', f'releaseChannel: {{{token}}}\n', settings),
        ('in a list as the schedule', '  schedule: null\n', f'  schedule:\n    - {token}\n', settings),
        ('in a mapping as the schedule', '  schedule: null\n', f'  schedule:\n    {token}\n', settings),
        ('in a mapping as the latest release', 'latest:\n', f'latest: {{{token}}}\nnext:\n', unread),
    ):
        yield _State(f'the token {name}', both, _rewriting(old, new), findings)


def _count_its_findings(device: _Device) -> None:
    """The program made to exit with the number of findings that reached its exit status, in place of 1 for any.

    A finding printed from a subshell, as one from a loop at the end of a pipe
    is, prints its line and loses the status. A status that is 1 for any
    number of findings would not tell where another finding of the device set
    it, so each is counted.
    """
    program = device.program.read_text()
    sets = '\n    found=1\n'
    assert program.count(sets) == 1, 'the program sets its status in one place'
    _ = device.program.write_text(program.replace(sets, '\n    found=$((found + 1))\n'))


def _devices(states: Iterable[_State]) -> list[list[_State]]:
    """`states` over as few devices as hold them, no two on one device that change a part in common.

    A reading asks about each part by itself, so one reading answers for a
    state of every part, where a device of its own for each state would run the
    program once for each of them. What a reading has one of, its exit status,
    is made to answer for each finding (`_count_its_findings`).
    """
    devices: list[list[_State]] = []
    for state in sorted(states, key=lambda one: len(one.parts.split()), reverse=True):
        parts = set(state.parts.split())
        for device in devices:
            if not any(parts & set(other.parts.split()) for other in device):
                device.append(state)
                break
        else:
            devices.append([state])
    return devices


#: Every state, each on one of the devices the cases below read.
DEVICES = _devices(
    [
        *_machine_states(),
        *_unit_states(),
        *_routing_states(),
        *_base_states(),
        *_networkd_states(),
        *_lease_states(),
        *_uplink_states(),
        *_database_states(),
        *_carrier_states(),
        *_console_states(),
    ]
)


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


def _asked(device: _Device) -> dict[str, set[str]]:
    """What the last reading asked of each stand-in, down to what tells asking from acting."""

    def calls(log: Path) -> list[str]:
        return log.read_text().splitlines() if log.exists() else []

    return {
        'systemctl': {call.split()[0] for call in device.systemd.take_calls()},
        'packages': set(calls(device.check_calls)),
        'machinectl': {call.split()[0] for call in calls(device.machinectl_calls)},
        'nsenter': {call.split(' -- ', 1)[1] for call in calls(device.nsenter_calls)},
        'ip': {call.split(' ', 1)[1] for call in calls(device.ip_calls)},
        'networkctl': {call.split()[0] for call in device.systemd.take_calls(NETWORKCTL)},
        'systemd-analyze': {call.split()[-2] for call in device.systemd.take_calls(SYSTEMD_ANALYZE)},
        'vtysh': set(calls(device.vtysh_calls)),
        'psql': {
            'read-only' if 'default_transaction_read_only=on' in call else call for call in calls(device.psql_calls)
        },
    }


#: What a reading asks of each stand-in, and all it asks. The package script is
#: asked only for `--check`, the mode that writes nothing (its own suite holds
#: that), the overlay member only for `zerotier-cli info`, run in its leader's
#: mount namespace, and a bridged machine only to show its `host0`, in its
#: leader's network namespace. networkd is asked only to list its links and to
#: assemble its configuration, the kernel only to list its rules, its links and
#: its addresses, the BGP daemon only to show the session's peer, and the
#: controller's database only in a session the server holds read-only.
QUESTIONS = {
    'systemctl': {'is-active', 'is-enabled'},
    'packages': {'--check'},
    'machinectl': {'show'},
    'nsenter': {f'{gateway.ZEROTIER_CLI} info', 'ip -o link show host0'},
    'ip': {
        'rule show',
        'link show',
        *(f'-o addr show dev {interface} scope global' for interface in (*DELEGATED, WAN_INTERFACE)),
    },
    'networkctl': {'list'},
    'systemd-analyze': {'cat-config'},
    'vtysh': {f'-c show bgp neighbors {PEER} json'},
    'psql': {'read-only'},
}


def _watched(device: _Device) -> tuple[_Reading, dict[str, set[str]]]:
    """One reading, held to change nothing on the device, and what it asked."""
    before = (_tree(device.root), device.systemd.enabled, device.systemd.active)
    _ = _asked(device)

    reading = _read(device)

    assert (_tree(device.root), device.systemd.enabled, device.systemd.active) == before
    return reading, _asked(device)


def test_a_healthy_device_gives_no_output_and_exit_status_zero(tmp_path: Path) -> None:
    """The reading is silent, and it asked every question it has."""
    reading, asked = _watched(_device(tmp_path))

    assert (reading.status, reading.lines, reading.errors) == (0, [], '')
    assert asked == QUESTIONS


@pytest.mark.parametrize('states', DEVICES, ids=[f'device-{index}' for index in range(len(DEVICES))])
def test_each_state_of_the_device_is_read_as_what_it_is(tmp_path: Path, states: Sequence[_State]) -> None:
    """One thing wrong is one line, which says what is wrong and names its playbook, and what is healthy is no line.

    Each device holds a state of several of its parts at once (`_devices`),
    and a failure names the states whose findings are not theirs. Each
    finding sets the exit status (`_count_its_findings`).

    Whatever its state, a reading asks and changes nothing: no verb that acts,
    no file touched. And no finding carries the token of the file the offer is
    read from, since the daily mail carries every finding whole.
    """
    device = _device(tmp_path)
    for state in states:
        state.arrange(device)
    _count_its_findings(device)

    reading, asked = _watched(device)

    left = [(finding['subject'], finding['title'], finding['state']) for finding in _findings(reading)]
    wrong: list[str] = []
    for state in states:
        found: list[str] = []
        for subject, title in state.findings:
            match = next((one for one in left if one[:2] == (subject, title)), None)
            if match is None:
                wrong.append(f'{state.name}: no finding for {subject} under "{title}"')
            else:
                left.remove(match)
                found.append(match[2])
        if len(found) == len(state.findings):
            try:
                state.says(device, found)
            except AssertionError as error:
                wrong.append(f'{state.name}: {found}: {error}')
    names = ', '.join(state.name for state in states)
    assert not wrong, '\n'.join([*wrong, 'the reading:', *reading.lines])
    assert not left, f'a finding that is none of those of: {names}'
    assert reading.errors == '', names
    assert reading.status == len(reading.lines), f'a finding that does not set the exit status, among: {names}'
    assert all(asked[tool] <= QUESTIONS[tool] for tool in QUESTIONS), names
    assert TOKEN not in '\n'.join(reading.lines)


def test_every_declared_playbook_title_exists_in_gateway_md_section_3() -> None:
    """Every title on `Playbooks` resolves to a bullet in `gateway.md §3`, where the reader of the morning's mail goes next."""
    assert set(asdict(gateway.PLAYBOOKS).values()) <= playbook_titles()


def test_the_base_is_read_against_the_declared_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another base can be the declared one: a device on it is healthy, and one on today's is not.

    The dash is a Debian revision of the same release, `/bin/sh` resolves
    into a merged `/usr`, and systemd is across the release that `machinectl
    terminate` changes at.
    """
    today = gateway.DEVICE_BASE
    shell = next(shell for shell in ('/usr/bin/dash', '/bin/dash') if shell != today.shell)
    another = replace(
        today, dash_version=DASH_REVISION, shell=shell, terminate_signals_nspawn=not today.terminate_signals_nspawn
    )
    monkeypatch.setattr(gateway, 'DEVICE_BASE', another)
    device = _device(tmp_path)
    assert _read(device).lines == []

    _ = device.dash_version.write_text(today.dash_version)
    _link_bin_sh(device.root, today.shell)
    _ = device.systemd_release.write_text(
        str(_systemd_release(terminate_signals_nspawn=today.terminate_signals_nspawn))
    )

    reading = _read(device)
    assert reading.status == 1
    assert {(finding['subject'], finding['title']) for finding in _findings(reading)} == {
        (subject, gateway.PLAYBOOKS.base) for subject in ('dash', '/bin/sh', 'systemd')
    }


def test_a_networkd_that_is_not_running_is_not_asked_about_its_links(tmp_path: Path) -> None:
    """A daemon that is not running manages nothing, whatever a stale state file says about a link."""
    device = _device(tmp_path)
    device.systemd.stop(persistence.NETWORKD_UNIT)
    _let_networkd_manage_a_port(device)
    _ = device.systemd.take_calls(NETWORKCTL)

    reading = _read(device)

    assert (reading.status, reading.lines) == (0, [])
    assert device.systemd.take_calls(NETWORKCTL) == []


@pytest.mark.parametrize(
    ('deferred', 'reported'),
    [
        ({RELEASE[0], 'v5.1.35+0000000'}, False),
        # Another release, one that a pattern made of the entry would match, one the entry starts with, and a pattern.
        (
            {
                RELEASE_BEFORE[0],
                RELEASE[0].replace('.', 'x').replace('+', '.'),
                RELEASE[0][:-1],
                f'{RELEASE[0][:-1]}?',
            },
            True,
        ),
    ],
    ids=['the-release', 'near-it'],
)
def test_a_deferred_release_alone_is_passed_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deferred: set[str], reported: bool
) -> None:
    monkeypatch.setattr(gateway, 'DEFERRED', frozenset(deferred))
    device = _device(tmp_path)
    _run_the_release_before(device)

    findings = _findings(_read(device))

    assert [finding['title'] for finding in findings] == ([gateway.PLAYBOOKS.offer] if reported else [])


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


@pytest.mark.parametrize('args', [('--check',), ('--certificates', 'extra')])
def test_an_argument_it_does_not_take_reads_nothing(tmp_path: Path, args: tuple[str, ...]) -> None:
    """A mistyped mode is refused on stderr rather than taken for the reading, so its exit status is not a verdict."""
    device = _device(tmp_path)

    reading = _read(device, *args)

    assert (reading.status, reading.lines) == (2, [])
    assert 'usage' in reading.errors
    assert device.systemd.take_calls() == []
    assert not device.check_calls.exists()


def test_the_state_alone_leaves_out_what_is_no_departure_from_the_declaration(tmp_path: Path) -> None:
    """`--state` holds the device to its declaration, which neither a loss of carrier that the kernel's log records departs from, nor a source of Sony's list that is away, an offer, or a record too old to say what is offered."""
    device = _device(tmp_path)
    for arrange in (
        _lose_carrier_within_the_window,
        _lose_the_sony_list,
        _run_the_release_before,
        _fetching_the_record_at(MORNING - timedelta(hours=73)),
    ):
        arrange(device)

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
