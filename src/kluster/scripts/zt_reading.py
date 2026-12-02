"""The join's reading: how the run reaches each member it dials, and the overlay's MTU.

`action.yml` runs `reading` once a join has reached its targets or given up,
passing or failing, and prints one `zt-reading:` line, so a run that could not
reach the home and one that could are read side by side. A job that joined
runs `again` as its last step once a later step has failed, which prints the
same reading as a `zt-reading(at-failure):` line: the paths as they stood when
the job failed, not only at the join. The line answers two questions:

* **Path** -- one field per member the run dials, named for the member as the
  roster names it, and `roots=` for the planet roots: `DIRECT` or `RELAY`, the
  latency ZeroTier measured, and the address family of the physical path. A
  `RELAY` member is reached through a root or ZeroTier's TCP relay rather than
  peer to peer. The members are the join's own targets (`dialed`): each one
  the roster places at a target's address, and each one a route of the run's
  names as the next hop to a target no member holds, which is how a `dns` run
  dials the gateway.
* **MTU** -- `mtu=` is the overlay interface's MTU as `ip link` reads it, and
  `netconf=` the MTU the network's configuration handed the daemon. The two
  agree once Central's value has reached the runner.

A field the reading could not read is the failure as one word: an `OSError`'s
`errno` name, or the exception's own name. A run cut short by the step's
`timeout` still prints what it had read by then, marked `cut=timeout`.

The repository is public, so its logs are: nothing printed carries the address
or port of a physical path. `redact` is the one filter, every line the reading
prints passes through it whichever label it carries, and `action.yml` routes
its own `zerotier-cli peers` dump through it too.

It is the `zt-reading` console script, and the action runs it by path from
the checkout instead, with `python3 -I -S`: the runner has no environment of
this project's at that step. Run that way it puts the checkout's `src/` on
`sys.path` itself and needs nothing past the standard library and
`kluster.conventions`, so it reads the members' node ids and the identities'
addresses from the roster rather than from literals of its own.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address, IPv4Network, ip_interface
from pathlib import Path
from types import FrameType
from typing import cast

if not __package__:
    # Run by path, as the action runs it: the checkout's `src/` is not on the
    # path of an interpreter with no environment of this project's.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kluster.conventions import overlay

#: One address of a physical path, with the port written after it, in each
#: form a tool writes one: ZeroTier's `<address>/<port>`, `<IPv4>:<port>`, and
#: `[<IPv6>]:<port>`. The IPv6 form is any run of hexadecimal digits, colons and
#: dots holding two colons or more, so an IPv4-mapped address goes with it;
#: anything else that shape takes, such as a MAC address, is redacted too,
#: which costs the reading nothing.
ADDRESS = re.compile(
    r'(?P<v6>\[[0-9A-Fa-f:.]+(?:%[\w.-]+)?\](?::\d+)?'
    r'|(?<![\w.:])(?=[0-9A-Fa-f.]*:[0-9A-Fa-f.]*:)[0-9A-Fa-f:.]+(?:%[\w.-]+)?(?:/\d+)?)'
    r'|(?P<v4>(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?:[/:]\d+)?(?!\w)(?!\.\d))'
)
#: The longest any one command the reading runs waits.
STEP_SECONDS = 3.0


def redact(text: str) -> str:
    """`text` with every address and port of a physical path replaced by its family alone."""
    return ADDRESS.sub(lambda found: '<ipv6>' if found['v6'] else '<ipv4>', text)


def outcome(error: BaseException) -> str:
    """A read that failed as one word, never with an address in it: its `errno` name, or the exception's own."""
    if isinstance(error, OSError) and error.errno is not None:
        return errno.errorcode.get(error.errno, type(error).__name__).lower()
    return type(error).__name__.lower()


def _hosts(text: str) -> list[IPv4Address]:
    """The host of every `host:port` target in a wait input, as the wait step reads it: separated by spaces or newlines."""
    hosts: list[IPv4Address] = []
    for word in text.split():
        host, _, _ = word.rpartition(':')
        with contextlib.suppress(ValueError):
            hosts.append(IPv4Address(host))
    return hosts


def _routes(text: str) -> list[tuple[IPv4Network, IPv4Address]]:
    """A join's `routes` input, one `<target> via <next hop>` per line, as the route step reads it."""
    routes: list[tuple[IPv4Network, IPv4Address]] = []
    for line in text.splitlines():
        match line.split():
            case [target, 'via', hop]:
                with contextlib.suppress(ValueError):
                    routes.append((IPv4Network(target), IPv4Address(hop)))
            case _:
                pass
    return routes


@dataclass(frozen=True)
class Inputs:
    """What a reading is taken from, which the join's reading keeps for the one a failing job takes again."""

    network_id: str
    #: The targets every one of which the join waited for, as `wait_for` is written.
    every: str = ''
    #: The targets the first answer among which ended the join's wait, as `wait_for_any` is written.
    any_of: str = ''
    #: The run's own routes, as `routes` is written.
    routes: str = ''

    def dialed(self) -> list[overlay.RosterEntry]:
        """The members the run dials: one at a target's address, or the next hop of the run's route to one.

        The route to a target is the one with the longest prefix holding it, as
        the kernel picks it.

        In the order the targets name them, each once. A target no member holds
        and no route of the run's carries names none.
        """
        routes = _routes(self.routes)
        members: list[overlay.RosterEntry] = []
        for host in _hosts(f'{self.every} {self.any_of}'):
            # The route the kernel takes for it: the longest prefix holding it.
            carrying = [route for route in routes if host in route[0]]
            hops = [host, *([max(carrying, key=lambda route: route[0].prefixlen)[1]] if carrying else [])]
            found = next((entry for hop in hops for entry in overlay.ROSTER if entry.address == hop), None)
            if found is not None and found not in members:
                members.append(found)
        return members


def _zerotier(command: str) -> object:
    done = subprocess.run(
        ['sudo', 'zerotier-cli', '-j', command], capture_output=True, text=True, timeout=STEP_SECONDS, check=True
    )
    return cast('object', json.loads(done.stdout))


def path(peer: dict[str, object] | None) -> str:
    """How one peer is reached: `DIRECT` or `RELAY`, the latency, and the physical path's family."""
    if peer is None:
        return 'absent'
    latency = peer.get('latency')
    measured = f'{latency}ms' if isinstance(latency, int) and latency >= 0 else '?ms'
    paths = cast('list[dict[str, object]]', peer.get('paths') or [])
    preferred = next((p for p in paths if p.get('preferred')), None)
    if preferred is None:
        return f'RELAY/{measured}'
    redacted = redact(str(preferred.get('address')))
    family = 'ipv6' if '<ipv6>' in redacted else 'ipv4' if '<ipv4>' in redacted else 'unknown'
    link = 'RELAY' if peer.get('tunneled') else 'DIRECT'
    return f'{link}/{measured}/{family}'


def key(name: str) -> str:
    """A roster name as a field name: the line is split at spaces, and several names hold one."""
    return '-'.join(name.split())


def _peers(members: Iterable[overlay.RosterEntry]) -> tuple[dict[str, str], str]:
    """Each member's path, found by its node id in the roster, and the roots'."""
    peers = cast('list[dict[str, object]]', _zerotier('peers'))
    by_node = {peer.get('address'): peer for peer in peers}
    paths = {
        key(entry.name): path(by_node.get(entry.node_id)) if isinstance(entry, overlay.EnrolledMember) else 'unknown'
        for entry in members
    }
    roots = [path(peer) for peer in peers if peer.get('role') == 'PLANET']
    return paths, ','.join(roots) or 'none'


def _network(network_id: str) -> tuple[IPv4Address | None, int | None, int | None]:
    """The member's overlay address, the interface's MTU as `ip link` reads it, and the configured MTU."""
    networks = cast('list[dict[str, object]]', _zerotier('listnetworks'))
    network = next((n for n in networks if n.get('nwid') == network_id), None)
    if network is None:
        return None, None, None
    member = next(
        (
            interface.ip
            for interface in map(ip_interface, cast('list[str]', network.get('assignedAddresses') or []))
            if isinstance(interface.ip, IPv4Address)
        ),
        None,
    )
    configured = network.get('mtu')
    device = str(network.get('portDeviceName'))
    links = subprocess.run(
        ['ip', '-j', 'link', 'show', 'dev', device], capture_output=True, text=True, timeout=STEP_SECONDS, check=True
    )
    (link,) = cast('list[dict[str, object]]', json.loads(links.stdout))
    mtu = link.get('mtu')
    return member, mtu if isinstance(mtu, int) else None, configured if isinstance(configured, int) else None


#: The fields every line opens with, in this order; each member's path follows,
#: in the order the run dials the members, and `error` closes it.
HEAD = ('member', 'roots', 'mtu', 'netconf')


class Reading:
    """The line, field by field as the reading takes it, so a reading cut short still prints what it had."""

    def __init__(self, label: str = 'zt-reading') -> None:
        self.label = label
        self.fields: dict[str, str] = {}

    def line(self, *, cut: bool = False) -> str:
        keys = [k for k in HEAD if k in self.fields]
        keys += [k for k in self.fields if k not in HEAD and k != 'error']
        keys += ['error'] if 'error' in self.fields else []
        fields = [f'{k}={self.fields[k]}' for k in keys]
        return redact(' '.join([f'{self.label}:', *fields, *(['cut=timeout'] if cut else [])]))


def reading(inputs: Inputs, taken: Reading) -> None:
    """Take the whole reading into `taken`."""
    fields = taken.fields
    members = inputs.dialed()
    try:
        paths, fields['roots'] = _peers(members)
        fields.update(paths)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        fields['roots'] = outcome(error)
        fields.update(dict.fromkeys((key(entry.name) for entry in members), outcome(error)))
    member: IPv4Address | None = None
    try:
        member, mtu, configured = _network(inputs.network_id)
        fields['mtu'] = str(mtu)
        fields['netconf'] = str(configured)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        fields['mtu'] = fields['netconf'] = outcome(error)
    fields['member'] = next((e.name for e in overlay.ROSTER if e.address == member), 'none')


def take(inputs: Callable[[], Inputs], taken: Reading) -> int:
    """Take a reading and print its line, which the step's `timeout` cutting it short does not stop."""

    def cut(_signal: int, _frame: FrameType | None) -> None:
        # Each command the reading runs has a timeout of its own, so the
        # step's `timeout` is a guard for whatever those do not reach; the
        # fields taken so far go out before it ends the reading.
        print(taken.line(cut=True), flush=True)
        os._exit(0)

    signal.signal(signal.SIGTERM, cut)
    try:
        reading(inputs(), taken)
    except Exception as error:  # noqa: BLE001 -- a reading that breaks says so in one word, with no traceback to leak a value
        taken.fields['error'] = type(error).__name__.lower()
    print(taken.line(), flush=True)
    return 0


def _kept(path: Path) -> Inputs:
    kept = cast('dict[str, object]', json.loads(path.read_text()))
    return Inputs(
        network_id=str(kept['network_id']),
        every=str(kept.get('every', '')),
        any_of=str(kept.get('any_of', '')),
        routes=str(kept.get('routes', '')),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='zt-reading', description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('redact', help='filter standard input to standard output')
    taking = commands.add_parser('reading', help="take the join's reading")
    taking.add_argument('network_id')
    taking.add_argument('--every', default='', help='the targets every one of which the join waited for')
    taking.add_argument('--any', default='', help='the targets the first answer among which ended the wait')
    taking.add_argument('--routes', default='', help="the run's own routes, one `<target> via <next hop>` per line")
    taking.add_argument('--keep', type=Path, help='where to keep the inputs for `again`')
    again = commands.add_parser('again', help="take the join's reading again, as a failing job does")
    again.add_argument('kept', type=Path, help='the file the join kept its inputs in')
    arguments = parser.parse_args(sys.argv[1:] if argv is None else argv)
    match cast('str', arguments.command):
        case 'redact':
            sys.stdout.write(redact(sys.stdin.read()))
            return 0
        case 'reading':
            inputs = Inputs(
                network_id=cast('str', arguments.network_id),
                every=cast('str', arguments.every),
                any_of=cast('str', arguments.any),
                routes=cast('str', arguments.routes),
            )
            kept = cast('Path | None', arguments.keep)
            if kept is not None:
                with contextlib.suppress(OSError):
                    kept.write_text(json.dumps(asdict(inputs)))
            return take(lambda: inputs, Reading())
        case _:
            kept = cast('Path', arguments.kept)
            return take(lambda: _kept(kept), Reading('zt-reading(at-failure)'))


if __name__ == '__main__':
    sys.exit(main())
