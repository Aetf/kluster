"""The ZeroTier join's install and waits, and its reading of how the run reaches each member it dials.

**The install and waits.** The action's package install and each wait end at the
one deadline the join's clock sets (`--deadline`, in seconds since the epoch).
The deadline is a wall-clock instant because it is shared across steps, and it
is only ever a cutoff: what ends a wait early is the event it waits for, and
what the deadline ends is the step, in an error naming what never came and how
long it was waited for. A deadline the clock did not set, an empty one, is
refused by name before anything is touched.

* `install` fetches `zerotier-one` from ZeroTier's Debian repository, verifies
  the signing key against a pinned primary fingerprint, verifies `InRelease`
  with GPG, checks `Packages` and the `.deb` by SHA-256, extracts the package
  with `dpkg-deb -x`, and reloads systemd units.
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

**The wait's reading.** A `wait` that lasts reads the same paths while it does,
and prints a `zt-reading(waiting):` line whenever one has changed, with the
seconds waited (`after=`). A reading taken once the target has answered shows
the path that works, and not the one the wait was for. Beside each member's
path, `<member>.mac=` says whether this host holds a hardware address for it,
which it asks for over the overlay: a member on a path with no address, and one
on a path with an address that still does not answer, wait for different things.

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

Everything the install, waits, and reading do to the host -- a command, a
connect, an HTTP fetch, the clock -- goes through one `Runner`, so each is a
function a caller can stand in for, and no command or fetch runs without a
bound.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address, IPv4Network, ip_interface
from pathlib import Path
from types import FrameType
from typing import Protocol, cast
from urllib.parse import unquote, urlsplit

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
#: wait makes once its opening rounds have passed.
STEP_SECONDS = 3.0
#: The longest a listing a wait prints on its way to an error waits.
LISTING_SECONDS = 5.0
#: Poll interval while waiting for `zerotier-cli info` after the service starts.
CONTROL_POLL_SECONDS = 0.2
#: Poll interval while waiting for a route's next hop to appear on a connected link.
ROUTE_POLL_SECONDS = 0.25
#: Timeout for each connect attempt during the opening rounds of `wait`.
INITIAL_PROBE_SECONDS = 1.0
#: Opening rounds of `wait` bounded by `INITIAL_PROBE_SECONDS` before widening to `STEP_SECONDS`.
INITIAL_PROBE_ROUNDS = 3
#: Sleep interval between failed rounds of `wait`.
WAIT_POLL_SECONDS = 0.5
#: The least time between two readings of a `wait` that lasts, and before its first.
WAIT_READING_SECONDS = 10.0
#: ZeroTier's published repository signing key URL.
ZEROTIER_KEY_URL = 'https://download.zerotier.com/contact%40zerotier.com.gpg'
#: The Debian package index path verified inside `InRelease` for the runner architecture.
PACKAGES_INDEX = 'main/binary-amd64/Packages'
#: The Debian package name installed from ZeroTier's repository.
ZEROTIER_PACKAGE = 'zerotier-one'
#: An OpenPGP v4 key fingerprint in uppercase hex.
FINGERPRINT = re.compile(r'^[0-9A-F]{40}$')
#: A SHA-256 hex digest in lowercase hex.
SHA256 = re.compile(r'^[0-9a-f]{64}$')
#: GnuPG `--status-fd` tags that fail signature verification on sight.
BAD_GPG_STATUS = frozenset(
    {'BADSIG', 'ERRSIG', 'EXPSIG', 'EXPKEYSIG', 'REVKEYSIG', 'NO_PUBKEY', 'FAILURE', 'ERROR', 'NODATA'}
)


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
    #: Fetch the bytes at an `https://` URL within the given seconds, raising `OSError` on failure.
    fetch: Callable[[str, float], bytes]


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


def _fetch(url: str, bound: float) -> bytes:
    if urlsplit(url).scheme != 'https':
        raise ValueError(f'refusing non-https URL: {url!r}')
    request = urllib.request.Request(url, headers={'User-Agent': 'kluster-agent'})
    with urllib.request.urlopen(request, timeout=bound) as response:
        return cast('bytes', response.read())


#: The host this runs on.
RUNNER = Runner(run=_run, connects=_connects, now=time.time, sleep=time.sleep, fetch=_fetch)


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


def _read_paths(runner: Runner, members: Sequence[overlay.RosterEntry], fields: dict[str, str]) -> None:
    """Read the roots' paths and each member's into `fields`."""
    try:
        paths, fields['roots'] = _peers(runner, members)
        fields.update(paths)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        fields['roots'] = outcome(error)
        fields.update(dict.fromkeys((key(entry.name) for entry in members), outcome(error)))


def _read_neighbors(runner: Runner, members: Sequence[overlay.RosterEntry], fields: dict[str, str]) -> None:
    """Read into `fields` whether the kernel holds a hardware address for each member."""
    for entry in members:
        try:
            neighbors = cast(
                'list[dict[str, object]]', _answer(runner, ['ip', '-j', 'neigh', 'show', str(entry.address)])
            )
            held = 'known' if any('lladdr' in neighbor for neighbor in neighbors) else 'unknown'
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            held = outcome(error)
        fields[f'{key(entry.name)}.mac'] = held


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
    _read_paths(runner, inputs.dialed(), fields)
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


def _check_deadline(runner: Runner, until: float, what: str) -> float:
    """Return remaining seconds until `until`, refusing if the deadline has passed."""
    remaining = until - runner.now()
    if remaining <= 0:
        raise Refused(f"{what} did not finish; the join's deadline has passed")
    return remaining


def _fetch_by_deadline(runner: Runner, url: str, until: float) -> bytes:
    """Fetch `url` within the remaining deadline, refusing on timeout or transport error."""
    bound = _check_deadline(runner, until, f'fetching {url}')
    try:
        data = runner.fetch(url, bound)
    except TimeoutError:
        raise Refused(f"fetching {url} had not ended after {bound:.0f} s; the join's deadline has passed") from None
    except OSError as error:
        if isinstance(getattr(error, 'reason', None), TimeoutError) or runner.now() >= until:
            raise Refused(f"fetching {url} had not ended after {bound:.0f} s; the join's deadline has passed") from None
        raise Refused(f'fetching {url} failed: {error}') from None
    if runner.now() >= until:
        raise Refused(f"fetching {url} exceeded the join's deadline")
    return data


def _primary_fingerprints(colons: str) -> list[str]:
    """Primary key fingerprints from `gpg --show-keys --with-colons` output."""
    fingerprints: list[str] = []
    expect_primary = False
    for line in colons.splitlines():
        fields = line.split(':')
        record = fields[0] if fields else ''
        if record == 'pub':
            expect_primary = True
        elif record == 'sub':
            expect_primary = False
        elif record == 'fpr' and expect_primary and len(fields) > 9:
            fingerprints.append(fields[9].upper())
            expect_primary = False
    return fingerprints


def _verify_gpg_status(status: str, fingerprint: str) -> None:
    """Refuse unless `status` proves a valid signature bound to primary `fingerprint` and carries no error."""
    primaries: list[str] = []
    for line in status.splitlines():
        if not line.startswith('[GNUPG:] '):
            continue
        parts = line.removeprefix('[GNUPG:] ').split()
        if not parts:
            continue
        tag, rest = parts[0], parts[1:]
        if tag in BAD_GPG_STATUS:
            raise Refused(f'InRelease signature verification reported {tag}: {" ".join(rest)}')
        if tag == 'VALIDSIG' and rest:
            # GnuPG DETAILS: field 10 (0-based index 9) is the primary key
            # fingerprint; field 1 (index 0) is the signing subkey or primary.
            primary = rest[9] if len(rest) >= 10 else rest[0]
            primaries.append(primary.upper())
    if not primaries or any(primary != fingerprint for primary in primaries):
        found = ', '.join(primaries) or 'none'
        raise Refused(f'InRelease was not signed by {fingerprint} (VALIDSIG primary: {found})')


def _inrelease_sha256(plaintext: str, target: str) -> str:
    """Expected lowercase SHA-256 hex digest of `target` from verified `InRelease` plaintext."""
    sections = 0
    in_sha256 = False
    digests: list[str] = []
    for line in plaintext.splitlines():
        if not line or not line[0].isspace():
            if line.startswith('SHA256:'):
                sections += 1
                in_sha256 = True
                remainder = line.removeprefix('SHA256:').strip()
                if remainder:
                    raise Refused(f'unexpected inline content on InRelease SHA256 header: {remainder!r}')
            else:
                in_sha256 = False
            continue
        if not in_sha256:
            continue
        parts = line.split()
        if len(parts) != 3 or not parts[1].isdigit():
            raise Refused(f'malformed line in InRelease SHA256 block: {line!r}')
        digest, _size, entry_path = parts
        if entry_path == target:
            lowered = digest.lower()
            if not SHA256.fullmatch(lowered):
                raise Refused(f'malformed SHA-256 digest for {target} in InRelease: {digest!r}')
            digests.append(lowered)
    if sections != 1:
        raise Refused(f'InRelease must contain a single SHA256 block (found {sections})')
    if len(digests) != 1:
        raise Refused(f'InRelease must contain a single SHA256 entry for {target} (found {len(digests)})')
    return digests[0]


def _safe_repo_filename(filename: str) -> str:
    """Return `filename` when it is a safe relative repository path, or refuse."""
    for candidate in (filename, unquote(filename)):
        parsed = urlsplit(candidate)
        parts = candidate.split('/')
        if (
            not candidate
            or parsed.scheme
            or parsed.netloc
            or parsed.query
            or parsed.fragment
            or candidate.startswith('/')
            or '\\' in candidate
            or any(char.isspace() for char in candidate)
            or any(part in ('', '.', '..') for part in parts)
        ):
            raise Refused(f'unsafe package Filename in Packages index: {filename!r}')
    return filename


def _package_entry(packages: str, package: str, version: str) -> tuple[str, str]:
    """Return `(filename, sha256)` for `package` at `version` from a Debian `Packages` index."""
    matches: list[tuple[str, str]] = []
    for stanza in re.split(r'\r?\n(?:[ \t]*\r?\n)+', packages.strip()):
        if not stanza:
            continue
        fields: dict[str, str] = {}
        duplicates: set[str] = set()
        for line in stanza.splitlines():
            if line[0].isspace():
                continue
            name, sep, value = line.partition(':')
            if not sep:
                continue
            field_name = name.strip().lower()
            if field_name in fields:
                duplicates.add(field_name)
            fields[field_name] = value.strip()
        if fields.get('package') != package or fields.get('version') != version:
            continue
        if duplicates & {'package', 'version', 'filename', 'sha256'}:
            raise Refused(f'Packages stanza for {package}={version} has duplicate fields')
        filename = fields.get('filename', '')
        digest = fields.get('sha256', '').lower()
        if not filename or not SHA256.fullmatch(digest):
            raise Refused(f'Packages stanza for {package}={version} lacks a valid Filename or SHA256')
        matches.append((_safe_repo_filename(filename), digest))
    if len(matches) != 1:
        raise Refused(f'Packages index must contain a single {package}={version} stanza (found {len(matches)})')
    return matches[0]


def install(
    runner: Runner,
    *,
    version: str,
    suite: str,
    fingerprint: str,
    repo: str,
    until: float,
    key_url: str = ZEROTIER_KEY_URL,
) -> None:
    """Fetch, verify, and extract the pinned `zerotier-one` `.deb` under `until`.

    Verifies the signing key against `fingerprint`, decrypts and verifies
    `InRelease` with GPG against only that key, checks `Packages` and the `.deb`
    against their SHA-256 digests, extracts directly with `dpkg-deb -x`, and
    reloads systemd units without running package maintainer scripts.
    """
    normalized = fingerprint.strip().upper()
    if not FINGERPRINT.fullmatch(normalized):
        raise Refused(f'invalid ZeroTier signing-key fingerprint: {fingerprint!r}')
    if not version.strip():
        raise Refused('ZeroTier version is empty')
    if not suite.strip() or '/' in suite or '..' in suite:
        raise Refused(f'invalid ZeroTier suite: {suite!r}')
    base = repo.rstrip('/')
    if urlsplit(base).scheme != 'https' or urlsplit(key_url).scheme != 'https':
        raise Refused(f'ZeroTier repository and key URLs must use https ({repo!r}, {key_url!r})')

    started = runner.now()
    print(f'installing {ZEROTIER_PACKAGE} {version} from {base} ({suite})', flush=True)
    with tempfile.TemporaryDirectory(prefix='zerotier-install-') as tmp:
        scratch = Path(tmp)
        import_gnupg = scratch / 'gnupg-import'
        verify_gnupg = scratch / 'gnupg-verify'
        import_gnupg.mkdir(mode=0o700)
        verify_gnupg.mkdir(mode=0o700)

        published = scratch / 'published.gpg'
        published.write_bytes(_fetch_by_deadline(runner, key_url, until))
        _done(runner, ['gpg', '--batch', '--homedir', str(import_gnupg), '--quiet', '--import', str(published)], until)
        keyring = scratch / 'zerotier.gpg'
        exported = _by_deadline(
            runner,
            ['gpg', '--batch', '--homedir', str(import_gnupg), '--output', str(keyring), '--export', normalized],
            until,
        )
        found: list[str] = []
        if exported.returncode == 0:
            shown = _by_deadline(
                runner,
                ['gpg', '--batch', '--homedir', str(verify_gnupg), '--show-keys', '--with-colons', str(keyring)],
                until,
            )
            if shown.returncode == 0:
                found = _primary_fingerprints(shown.stdout)
        if found != [normalized]:
            found_text = ', '.join(found) or 'none'
            raise Refused(f"ZeroTier's published signing key is not {normalized} (found: {found_text})")

        inrelease_url = f'{base}/dists/{suite}/InRelease'
        inrelease = scratch / 'InRelease'
        inrelease.write_bytes(_fetch_by_deadline(runner, inrelease_url, until))
        plaintext_path = scratch / 'InRelease.plain'
        verified = _by_deadline(
            runner,
            [
                'gpg',
                '--batch',
                '--homedir',
                str(verify_gnupg),
                '--no-default-keyring',
                '--keyring',
                str(keyring),
                '--trust-model',
                'always',
                '--status-fd',
                '1',
                '--output',
                str(plaintext_path),
                '--decrypt',
                str(inrelease),
            ],
            until,
        )
        if verified.returncode != 0:
            detail = verified.stderr.strip() or 'no error output'
            raise Refused(f'InRelease GPG verification failed (exit {verified.returncode}): {detail}')
        _verify_gpg_status(verified.stdout, normalized)
        if not plaintext_path.is_file():
            raise Refused('InRelease GPG verification produced no plaintext output')
        try:
            plaintext = plaintext_path.read_text(encoding='utf-8')
        except UnicodeDecodeError as error:
            raise Refused(f'verified InRelease plaintext is not valid UTF-8: {error}') from None
        expected_packages_sha256 = _inrelease_sha256(plaintext, PACKAGES_INDEX)

        packages_url = f'{base}/dists/{suite}/{PACKAGES_INDEX}'
        packages_bytes = _fetch_by_deadline(runner, packages_url, until)
        actual_packages_sha256 = hashlib.sha256(packages_bytes).hexdigest()
        if actual_packages_sha256 != expected_packages_sha256:
            raise Refused(
                f'{PACKAGES_INDEX} SHA-256 mismatch: expected {expected_packages_sha256}, got {actual_packages_sha256}'
            )
        try:
            packages_text = packages_bytes.decode('utf-8')
        except UnicodeDecodeError as error:
            raise Refused(f'{PACKAGES_INDEX} is not valid UTF-8: {error}') from None
        filename, expected_deb_sha256 = _package_entry(packages_text, ZEROTIER_PACKAGE, version)

        deb_url = f'{base}/{filename}'
        deb_bytes = _fetch_by_deadline(runner, deb_url, until)
        actual_deb_sha256 = hashlib.sha256(deb_bytes).hexdigest()
        if actual_deb_sha256 != expected_deb_sha256:
            raise Refused(f'{filename} SHA-256 mismatch: expected {expected_deb_sha256}, got {actual_deb_sha256}')

        _check_deadline(runner, until, f'installing {ZEROTIER_PACKAGE} {version}')
        deb_path = scratch / f'{ZEROTIER_PACKAGE}.deb'
        deb_path.write_bytes(deb_bytes)
        _done(runner, ['sudo', 'dpkg-deb', '-x', str(deb_path), '/'], until)
        _done(runner, ['sudo', 'systemctl', 'daemon-reload'], until)
    print(f'installed {ZEROTIER_PACKAGE} {version} in {_since(runner, started)} s', flush=True)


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
        runner.sleep(min(until - runner.now(), CONTROL_POLL_SECONDS))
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
            runner.sleep(min(until - runner.now(), ROUTE_POLL_SECONDS))
        _done(runner, ['sudo', 'ip', 'route', 'replace', target, 'via', hop], until)
        print(f'{target} via {hop} installed', flush=True)


def _probe_bound(runner: Runner, until: float, attempt: int) -> float:
    """The seconds one `wait` connect attempt may take: shorter on opening rounds, then `STEP_SECONDS`."""
    cap = INITIAL_PROBE_SECONDS if attempt <= INITIAL_PROBE_ROUNDS else STEP_SECONDS
    return min(cap, _left(runner, until))


#: A latency as `path` writes one, whose moves are no change of a path.
MEASURED = re.compile(r'\b\d+ms\b')


class PathChanges:
    """The paths to `members` as a wait sees them: read at `WAIT_READING_SECONDS`, printed where one has changed."""

    def __init__(self, runner: Runner, members: Sequence[overlay.RosterEntry]) -> None:
        self.runner = runner
        self.members = members
        self.started = self.read_at = runner.now()
        self.told = ''

    def look(self) -> None:
        """Take a reading if one is due, and print it if it says something else than the last one printed."""
        now = self.runner.now()
        if now - self.read_at < WAIT_READING_SECONDS:
            return
        self.read_at = now
        taken = Reading('zt-reading(waiting)')
        _read_paths(self.runner, self.members, taken.fields)
        _read_neighbors(self.runner, self.members, taken.fields)
        line = taken.line()
        if (told := MEASURED.sub('ms', line)) != self.told:
            self.told = told
            print(f'{line} after={_since(self.runner, self.started)}s', flush=True)


def wait(runner: Runner, every: str, any_of: str, until: float, routes: str = '') -> None:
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
    targets rather than assumed. Opening rounds use `INITIAL_PROBE_SECONDS` so
    blackholed packets while the overlay interface comes up return quickly, then
    widen to `STEP_SECONDS` for slower relayed links. While the wait lasts, the
    paths to the members it dials, over the run's own `routes` where one leads,
    are read and each change is printed (`PathChanges`), and every tenth round
    prints the `peers` listing through `redact`. A dependency still unmet at `until`
    fails the join naming every target it holds, with the network listing beside
    it.
    """
    each, first = every.split(), any_of.split()
    pending = [[target] for target in each] + ([first] if first else [])
    if not pending:
        return
    named = [f'each of {" ".join(each)}'] if each else []
    named += [f'the first of {" ".join(first)}'] if first else []
    print(f"waiting for {' and '.join(named)} to answer over ZeroTier, until the join's deadline", flush=True)
    started, attempts = runner.now(), 0
    changes = PathChanges(runner, Inputs('', every=every, any_of=any_of, routes=routes).dialed())
    while True:
        attempts += 1
        unmet: list[list[str]] = []
        for alternatives in pending:
            answered = next(
                (target for target in alternatives if runner.connects(target, _probe_bound(runner, until, attempts))),
                None,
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
        changes.look()
        if attempts % 10 == 0:
            ran = runner.run(['sudo', 'zerotier-cli', 'peers'], bound=LISTING_SECONDS)
            print(redact(ran.stdout + ran.stderr), end='', flush=True)
        left = until - runner.now()
        if left <= 0:
            break
        runner.sleep(min(left, WAIT_POLL_SECONDS))
    _shown(runner, ['sudo', 'zerotier-cli', 'listnetworks'])
    raise Refused(
        f'{" ".join(target for alternatives in pending for target in alternatives)} unreachable over ZeroTier '
        f"after {attempts} attempts, {_since(runner, started)} s; the join's deadline has passed"
    )


def _waited(text: str, waits: Callable[[float], None]) -> int:
    """Run a deadline-bounded step under `text`, a failure printed as the step's error annotation."""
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
    installing = commands.add_parser(
        'install', help='fetch, verify, and extract the pinned zerotier-one .deb from ZeroTier Debian repo'
    )
    installing.add_argument('--version', required=True, help='pinned zerotier-one Debian package version')
    installing.add_argument('--suite', required=True, help='Debian repository suite name')
    installing.add_argument('--fingerprint', required=True, help='pinned signing-key primary fingerprint')
    installing.add_argument('--repo', required=True, help='Debian repository base URL')
    installing.add_argument('--key-url', default=ZEROTIER_KEY_URL, help='published signing-key URL')
    joining = commands.add_parser(
        'join', help="install the member's identity, read from IDENTITY, and join once the service answers"
    )
    joining.add_argument('network_id')
    routing = commands.add_parser('install-routes', help="install the run's own routes once each next hop is on-link")
    routing.add_argument('--routes', default='', help="the run's own routes, one `<target> via <next hop>` per line")
    waiting = commands.add_parser('wait', help='wait for the targets the run dials to answer')
    waiting.add_argument('--every', default='', help='targets every one of which has to answer')
    waiting.add_argument('--any', default='', help='targets the first of which to answer meets them all')
    waiting.add_argument('--routes', default='', help="the run's own routes, by which its targets name their members")
    for bounded in (installing, joining, routing, waiting):
        bounded.add_argument('--deadline', required=True, help="the join's deadline, in seconds since the epoch")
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
        case 'install':
            version = cast('str', arguments.version)
            suite = cast('str', arguments.suite)
            fingerprint = cast('str', arguments.fingerprint)
            repo = cast('str', arguments.repo)
            key_url = cast('str', arguments.key_url)
            return _waited(
                arguments.deadline,
                lambda until: install(
                    runner,
                    version=version,
                    suite=suite,
                    fingerprint=fingerprint,
                    repo=repo,
                    until=until,
                    key_url=key_url,
                ),
            )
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
            routes = cast('str', arguments.routes)
            return _waited(arguments.deadline, lambda until: wait(runner, every, any_of, until, routes))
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
