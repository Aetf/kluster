"""The ZeroTier join's waits, and its reading of how the run reaches each member it dials.

**The waits.** A join waits three times, and each wait ends at the one deadline
the join's clock sets (`--deadline`, in seconds since the epoch). The deadline
is a wall-clock instant because it is shared across steps, and it is only ever
a cutoff: what ends a wait early is the event it waits for, and what the
deadline ends is the wait, in an error naming what never came and how long it
was waited for. A deadline the clock did not set, an empty one, is refused by
name before anything is touched.

* `join` installs the member's identity, starts the service, waits for it to
  answer on its local control port, and joins the network.
* `install-routes` installs each of the run's own routes once its next hop is
  on a link of this host.
* `wait` waits for the targets the run dials to accept a TCP connection.

**The reading.** `reading` runs once a join has reached its targets or given
up, passing or failing, and prints one `zt-reading:` line, so a run that could
not reach the home and one that could are read side by side. A job that joined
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
or port of a physical path. `redact` is the one filter: every line the reading
prints passes through it whichever label it carries, and so does the `peers`
listing a wait prints.

It is the `zt-reading` console script, and the join runs it by path from the
checkout instead, with `python3 -I -S`: the runner has no environment of this
project's at those steps. Run that way it puts the checkout's `src/` on
`sys.path` itself and needs nothing past the standard library, `kluster.lib`
and `kluster.conventions`, so it reads the members' node ids and the
identities' addresses from the roster rather than from literals of its own.

Everything the waits and the reading do to the host -- a command, a connect,
the clock -- goes through one `Runner`, so each is a function a caller can
stand in for, and no command runs without a bound.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address, IPv4Network, ip_interface
from pathlib import Path
from types import FrameType
from typing import Protocol, cast

if not __package__:
    # Run by path, as the action runs it: the checkout's `src/` is not on the
    # path of an interpreter with no environment of this project's.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kluster.conventions import overlay
from kluster.lib import Refused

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
#: The longest any one command the reading runs waits, and any one attempt a
#: wait makes.
STEP_SECONDS = 3.0
#: The longest a listing a wait prints on its way to an error waits.
LISTING_SECONDS = 5.0


##
## The host
##


class Run(Protocol):
    """Runs `argv` with `stdin` as its input, and returns its exit and both its outputs.

    `bound` ends the command after that many seconds, whatever privilege it
    runs with. Its exit is then one of `ENDED`, and its error output says so.
    """

    def __call__(self, argv: Sequence[str], *, bound: float, stdin: str = '') -> subprocess.CompletedProcess[str]: ...


@dataclass(frozen=True)
class Runner:
    """Everything this module does to the host it runs on."""

    run: Run
    #: Whether a TCP connection to a `host:port` target opens within the given seconds.
    connects: Callable[[str, float], bool]
    #: The wall clock, in seconds since the epoch, which the deadline is written in.
    now: Callable[[], float]
    sleep: Callable[[float], None]


#: The exit of a command its bound ended. uutils' `timeout` reports 124, or 128
#: plus the signal, by its release. GNU's sends the signal to its own process
#: group as well, so a KILL ends it too.
ENDED = (124, 128 + signal.SIGKILL, -signal.SIGKILL)


def _run(argv: Sequence[str], *, bound: float, stdin: str = '') -> subprocess.CompletedProcess[str]:
    # `timeout` goes on the command's side of `sudo`, where it has the
    # privilege to kill the command itself. From outside, a KILL ends `sudo`
    # alone and leaves the command running, and `sudo` hands on only a signal
    # the command may ignore. KILL comes first, with nothing gentler before
    # it, since no command here has anything to clean up. What KILL cannot
    # end, a command the kernel holds in an uninterruptible wait, is left to
    # the cap of the step this runs in.
    privilege = 1 if argv[0] == 'sudo' else 0
    bounded = [*argv[:privilege], 'timeout', '--verbose', '--signal=KILL', f'{bound:g}', *argv[privilege:]]
    return subprocess.run(bounded, input=stdin, capture_output=True, text=True, check=False)


def _connects(target: str, bound: float) -> bool:
    host, _, port = target.rpartition(':')
    try:
        with socket.create_connection((host, int(port)), timeout=bound):
            return True
    except (OSError, ValueError):
        return False


#: The host this runs on.
RUNNER = Runner(run=_run, connects=_connects, now=time.time, sleep=time.sleep)


##
## The reading
##


def redact(text: str) -> str:
    """`text` with every address and port of a physical path replaced by its family alone."""
    return ADDRESS.sub(lambda found: '<ipv6>' if found['v6'] else '<ipv4>', text)


def outcome(error: BaseException) -> str:
    """A read that failed as one word, never with an address in it: its `errno` name, or the exception's own."""
    if isinstance(error, OSError) and error.errno is not None:
        return errno.errorcode.get(error.errno, type(error).__name__).lower()
    return type(error).__name__.lower()


def _hosts(text: str) -> list[IPv4Address]:
    """The host of every `host:port` target in a wait input, as `wait` reads it: separated by spaces or newlines."""
    hosts: list[IPv4Address] = []
    for word in text.split():
        host, _, _ = word.rpartition(':')
        with contextlib.suppress(ValueError):
            hosts.append(IPv4Address(host))
    return hosts


def route(line: str) -> tuple[str, str] | None:
    """One line of a join's `routes` input as its target and next hop, or `None` for a blank line.

    A line is `<target> via <next hop>`; a line of any other form raises
    `ValueError` naming it.
    """
    match line.split():
        case []:
            return None
        case [target, 'via', hop]:
            return target, hop
        case _:
            raise ValueError(f"{line!r} is not a route of the form '<target> via <next hop>'")


def _routes(text: str) -> list[tuple[IPv4Network, IPv4Address]]:
    """The routes of a join's `routes` input that name an IPv4 target and next hop, any other line passed over."""
    routes: list[tuple[IPv4Network, IPv4Address]] = []
    for line in text.splitlines():
        with contextlib.suppress(ValueError):
            if (found := route(line)) is not None:
                routes.append((IPv4Network(found[0]), IPv4Address(found[1])))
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


def _answer(runner: Runner, argv: Sequence[str]) -> object:
    """The JSON a command of the reading prints; one that fails, or that its bound ended, raises."""
    ran = runner.run(argv, bound=STEP_SECONDS)
    if ran.returncode in ENDED:
        raise subprocess.TimeoutExpired(argv, STEP_SECONDS)
    ran.check_returncode()
    return cast('object', json.loads(ran.stdout))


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


def _peers(runner: Runner, members: Iterable[overlay.RosterEntry]) -> tuple[dict[str, str], str]:
    """Each member's path, found by its node id in the roster, and the roots'."""
    peers = cast('list[dict[str, object]]', _answer(runner, ['sudo', 'zerotier-cli', '-j', 'peers']))
    by_node = {peer.get('address'): peer for peer in peers}
    paths = {
        key(entry.name): path(by_node.get(entry.node_id)) if isinstance(entry, overlay.EnrolledMember) else 'unknown'
        for entry in members
    }
    roots = [path(peer) for peer in peers if peer.get('role') == 'PLANET']
    return paths, ','.join(roots) or 'none'


def _network(runner: Runner, network_id: str) -> tuple[IPv4Address | None, int | None, int | None]:
    """The member's overlay address, the interface's MTU as `ip link` reads it, and the configured MTU."""
    networks = cast('list[dict[str, object]]', _answer(runner, ['sudo', 'zerotier-cli', '-j', 'listnetworks']))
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
    links = _answer(runner, ['ip', '-j', 'link', 'show', 'dev', device])
    (link,) = cast('list[dict[str, object]]', links)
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


def reading(runner: Runner, inputs: Inputs, taken: Reading) -> None:
    """Take the whole reading into `taken`."""
    fields = taken.fields
    members = inputs.dialed()
    try:
        paths, fields['roots'] = _peers(runner, members)
        fields.update(paths)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        fields['roots'] = outcome(error)
        fields.update(dict.fromkeys((key(entry.name) for entry in members), outcome(error)))
    member: IPv4Address | None = None
    try:
        member, mtu, configured = _network(runner, inputs.network_id)
        fields['mtu'] = str(mtu)
        fields['netconf'] = str(configured)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        fields['mtu'] = fields['netconf'] = outcome(error)
    fields['member'] = next((e.name for e in overlay.ROSTER if e.address == member), 'none')


def take(runner: Runner, inputs: Callable[[], Inputs], taken: Reading) -> int:
    """Take a reading and print its line, which the step's `timeout` cutting it short does not stop."""

    def cut(_signal: int, _frame: FrameType | None) -> None:
        # Each command the reading runs has a bound of its own, so the
        # step's `timeout` is a guard for whatever those cannot end; the
        # fields taken so far go out before it ends the reading.
        print(taken.line(cut=True), flush=True)
        os._exit(0)

    signal.signal(signal.SIGTERM, cut)
    try:
        reading(runner, inputs(), taken)
    except Exception as error:  # noqa: BLE001 -- a reading that breaks says so in one word, with no traceback to leak a value
        taken.fields['error'] = type(error).__name__.lower()
    print(taken.line(), flush=True)
    return 0


##
## The waits
##


def deadline(text: str) -> float:
    """The join's deadline as the clock step wrote it, which an empty text never is.

    A clock step that was skipped, or that wrote its output under another name,
    leaves the deadline empty, which arithmetic on it would read as the epoch:
    the wait would fail at once and blame what it waited for.
    """
    if not text.strip().isdigit():
        raise Refused(f"the join's clock set no deadline ({text!r}), so there is none to wait under")
    return float(text)


def _left(runner: Runner, until: float) -> float:
    """The seconds left until the deadline, and at least one, so a spent deadline still tries once."""
    return max(1.0, until - runner.now())


def _attempt(runner: Runner, until: float) -> float:
    """The seconds one attempt may take: a step's, or what is left until the deadline if that is less."""
    return min(STEP_SECONDS, _left(runner, until))


def _since(runner: Runner, started: float) -> int:
    return int(runner.now() - started)


def _shown(runner: Runner, argv: Sequence[str]) -> None:
    """Print what a diagnostic command prints on the way to an error, whatever its exit."""
    ran = runner.run(argv, bound=LISTING_SECONDS)
    print(ran.stdout + ran.stderr, end='', flush=True)


def _by_deadline(
    runner: Runner, argv: Sequence[str], until: float, *, stdin: str = ''
) -> subprocess.CompletedProcess[str]:
    """Run a command to its own exit, or refuse by name one the deadline ended first."""
    bound = _left(runner, until)
    ran = runner.run(argv, bound=bound, stdin=stdin)
    if ran.returncode in ENDED:
        raise Refused(f"{shlex.join(argv)} had not ended after {bound:.0f} s; the join's deadline has passed")
    return ran


def _done(runner: Runner, argv: Sequence[str], until: float, *, stdin: str = '') -> str:
    """Run a command the join cannot go on without, and return its standard output.

    A failure names the command and its error output alone: `tee`, handed the
    member's secret identity, echoes it to its standard output.
    """
    ran = _by_deadline(runner, argv, until, stdin=stdin)
    if ran.returncode != 0:
        raise Refused(f'{shlex.join(argv)} exited {ran.returncode}: {ran.stderr.strip() or "no error output"}')
    return ran.stdout


#: The ZeroTier service's home, which holds the member's identity.
ZEROTIER_HOME = Path('/var/lib/zerotier-one')


def join(runner: Runner, network_id: str, identity: str, until: float) -> None:
    """Install `identity` as the member's, start the service, and join `network_id` once the service answers.

    `systemctl start` returns once the service's process has started, which is
    before the service listens on its local control port, and a `zerotier-cli`
    command that cannot reach that port fails at once: the join prints
    `0 join connection failed` and exits 1. So the join waits until
    `zerotier-cli info` answers, which it does only once the service serves its
    control API. A service that has not answered by `until` is never joined.
    """
    secret = str(ZEROTIER_HOME / 'identity.secret')
    _done(runner, ['sudo', 'systemctl', 'stop', 'zerotier-one'], until)
    _done(runner, ['sudo', 'tee', secret], until, stdin=identity)
    _done(runner, ['sudo', 'chmod', '600', secret], until)
    public = _done(runner, ['sudo', 'zerotier-idtool', 'getpublic', secret], until)
    _done(runner, ['sudo', 'tee', str(ZEROTIER_HOME / 'identity.public')], until, stdin=public)
    _done(runner, ['sudo', 'systemctl', 'start', 'zerotier-one'], until)

    print(
        'waiting for the ZeroTier service to answer on its local control port (zerotier-cli info) before it joins',
        flush=True,
    )
    started, attempts = runner.now(), 0
    while True:
        attempts += 1
        ran = runner.run(['sudo', 'zerotier-cli', 'info'], bound=_attempt(runner, until))
        answer = (ran.stdout + ran.stderr).rstrip('\n')
        if ran.returncode == 0:
            break
        if runner.now() >= until:
            _shown(runner, ['sudo', 'systemctl', 'status', '--no-pager', 'zerotier-one'])
            raise Refused(
                'the ZeroTier service never answered on its local control port, after '
                f"{attempts} attempts, {_since(runner, started)} s; the join's deadline has passed "
                f'(zerotier-cli info last printed: {answer or "nothing"})'
            )
        runner.sleep(1)
    print(
        'the ZeroTier service answered on its local control port after '
        f'{attempts} attempts, {_since(runner, started)} s: {answer}',
        flush=True,
    )
    joined = _by_deadline(runner, ['sudo', 'zerotier-cli', 'join', network_id], until)
    answer = (joined.stdout + joined.stderr).strip()
    if joined.returncode != 0:
        raise Refused(f'the ZeroTier service refused the join: {answer or "no answer"}')
    print(answer, flush=True)


def install_routes(runner: Runner, routes: str, until: float) -> None:
    """Install each of `routes`, one `<target> via <next hop>` per line, once its next hop is on a link of this host.

    Every line is read before any route is installed, so a line of another form
    refuses the whole input rather than leaving the routes above it installed
    and itself dropped. The kernel takes a `via` only on a link it is directly
    connected to, which the next hop is once the member holds its overlay
    address. A next hop on no link by `until` fails the join there, before the
    run dials anything, with the network listing beside it.
    """
    try:
        found = [each for line in routes.splitlines() if (each := route(line)) is not None]
    except ValueError as error:
        raise Refused(str(error)) from None
    for target, hop in found:
        print(f'waiting for {hop} to be on a link of this host, to route {target} through it', flush=True)
        started = runner.now()
        # `ip route get` names a gateway of its own for an address that is not
        # on a connected link, none for one that is, and fails for one it has
        # no route to at all.
        while (
            asked := runner.run(['ip', '-4', 'route', 'get', hop], bound=STEP_SECONDS)
        ).returncode != 0 or ' via ' in asked.stdout:
            if runner.now() >= until:
                _shown(runner, ['sudo', 'zerotier-cli', 'listnetworks'])
                raise Refused(
                    f'{hop} is on no link of this host after {_since(runner, started)} s, so {target} '
                    "cannot be routed through it; the join's deadline has passed"
                )
            runner.sleep(1)
        _done(runner, ['sudo', 'ip', 'route', 'replace', target, 'via', hop], until)
        print(f'{target} via {hop} installed', flush=True)


def wait(runner: Runner, every: str, any_of: str, until: float) -> None:
    """Wait for each of the `every` targets to accept a TCP connection, and for the first of the `any_of` targets to.

    Both are `host:port` targets separated by spaces or newlines. Each `every`
    target is a dependency of its own, so a run that dials two members learns
    here, and not at its own first dial, that one of them has no path yet. The
    `any_of` targets are one dependency together, met by the first of them to
    answer: equivalent services, of which one down fails only what depends on
    it. The wait goes in rounds, each trying every target still unmet once; a
    target that answers is reported and not tried again.

    The flow rules drop a run's first packets until the peer's certificate of
    ownership has arrived (physical/gateway.md §2.3), and a fresh runner needs a
    moment to find a path to each peer, so readiness is asserted against the
    targets rather than assumed. Every tenth round prints the `peers` listing
    through `redact`. A dependency still unmet at `until` fails the join naming
    every target it holds, with the network listing beside it.
    """
    each, first = every.split(), any_of.split()
    pending = [[target] for target in each] + ([first] if first else [])
    if not pending:
        return
    named = [f'each of {" ".join(each)}'] if each else []
    named += [f'the first of {" ".join(first)}'] if first else []
    print(f"waiting for {' and '.join(named)} to answer over ZeroTier, until the join's deadline", flush=True)
    started, attempts = runner.now(), 0
    while True:
        attempts += 1
        unmet: list[list[str]] = []
        for alternatives in pending:
            answered = next(
                (target for target in alternatives if runner.connects(target, _attempt(runner, until))), None
            )
            if answered is None:
                unmet.append(alternatives)
            else:
                # The line's form is fixed: physical/gateway-cutover.md §8.3
                # takes gateway.md §2.4's item 4 off the gateway's leading
                # `<host> reachable after N attempts` and item 7 off its
                # trailing `S s`, the seconds from `zerotier-cli join` returning
                # to this connect. N counts the rounds this target was tried in.
                print(f'{answered} reachable after {attempts} attempts, {_since(runner, started)} s', flush=True)
        if not unmet:
            return
        pending = unmet
        if attempts % 10 == 0:
            ran = runner.run(['sudo', 'zerotier-cli', 'peers'], bound=LISTING_SECONDS)
            print(redact(ran.stdout + ran.stderr), end='', flush=True)
        left = until - runner.now()
        if left <= 0:
            break
        runner.sleep(min(left, STEP_SECONDS))
    _shown(runner, ['sudo', 'zerotier-cli', 'listnetworks'])
    raise Refused(
        f'{" ".join(target for alternatives in pending for target in alternatives)} unreachable over ZeroTier '
        f"after {attempts} attempts, {_since(runner, started)} s; the join's deadline has passed"
    )


def _waited(text: str, waits: Callable[[float], None]) -> int:
    """Run one of the waits under the deadline `text`, a failure printed as the step's error annotation."""
    try:
        waits(deadline(text))
    except Refused as refused:
        print(f'::error::{refused}', flush=True)
        return 1
    return 0


def _kept(path: Path) -> Inputs:
    kept = cast('dict[str, object]', json.loads(path.read_text()))
    return Inputs(
        network_id=str(kept['network_id']),
        every=str(kept.get('every', '')),
        any_of=str(kept.get('any_of', '')),
        routes=str(kept.get('routes', '')),
    )


def main(argv: list[str] | None = None, runner: Runner = RUNNER) -> int:
    parser = argparse.ArgumentParser(prog='zt-reading', description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest='command', required=True)
    joining = commands.add_parser(
        'join', help="install the member's identity, read from IDENTITY, and join once the service answers"
    )
    joining.add_argument('network_id')
    routing = commands.add_parser('install-routes', help="install the run's own routes once each next hop is on-link")
    routing.add_argument('--routes', default='', help="the run's own routes, one `<target> via <next hop>` per line")
    waiting = commands.add_parser('wait', help='wait for the targets the run dials to answer')
    waiting.add_argument('--every', default='', help='targets every one of which has to answer')
    waiting.add_argument('--any', default='', help='targets the first of which to answer meets them all')
    for waits in (joining, routing, waiting):
        waits.add_argument('--deadline', required=True, help="the join's deadline, in seconds since the epoch")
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
        case 'join':
            network_id = cast('str', arguments.network_id)
            # From the environment rather than the command line, which every
            # process on the host can read.
            identity = os.environ.get('IDENTITY', '')
            return _waited(arguments.deadline, lambda until: join(runner, network_id, identity, until))
        case 'install-routes':
            routes = cast('str', arguments.routes)
            return _waited(arguments.deadline, lambda until: install_routes(runner, routes, until))
        case 'wait':
            every, any_of = cast('str', arguments.every), cast('str', arguments.any)
            return _waited(arguments.deadline, lambda until: wait(runner, every, any_of, until))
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
            return take(runner, lambda: inputs, Reading())
        case _:
            kept = cast('Path', arguments.kept)
            return take(runner, lambda: _kept(kept), Reading('zt-reading(at-failure)'))


if __name__ == '__main__':
    sys.exit(main())
