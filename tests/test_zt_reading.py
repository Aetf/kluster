"""The join's reading: the filter that keeps physical paths out of a public log, and the members it reads.

The reading runs as the action runs it, by path under `python3 -I -S`, so the
cases also hold that the script needs nothing past the standard library,
`kluster.lib` and `kluster.conventions`.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

import process_sessions
import pytest
import waiting
from peer_listings import PEER_PORTS, PEERS, addresses, peer, zerotier_stand_ins

from kluster import conventions
from kluster.scripts import zt_reading

#: The script, run by path as the action runs it.
READING = Path(zt_reading.__file__)


def test_the_peer_listing_keeps_each_paths_kind_and_latency_and_no_address() -> None:
    """The repository is public, so a listing in its log may say how a peer is reached and never where.

    The finder is shown to see every address in the listing first, so its
    finding none afterwards is a finding.
    """
    assert len(addresses(PEERS)) == 6, addresses(PEERS)

    redacted = zt_reading.redact(PEERS)

    assert addresses(redacted) == [], redacted
    assert [port for port in PEER_PORTS if port in redacted] == [], redacted
    # Every column up to the path is the daemon's, and stays.
    kept = [line.split()[:5] for line in redacted.splitlines()[2:]]
    assert kept == [line.split()[:5] for line in PEERS.splitlines()[2:]], redacted
    families = [line.split()[-1] for line in redacted.splitlines()[2:-1]]
    assert families == ['<ipv4>', '<ipv6>', '<ipv6>', '<ipv6>', '<ipv6>', '<ipv4>'], redacted


def _roster(name: str) -> conventions.overlay.EnrolledMember:
    entry = conventions.overlay.member(name)
    assert isinstance(entry, conventions.overlay.EnrolledMember), name
    return entry


def test_the_reading_reads_each_member_the_join_dialed_by_its_node_id_in_the_roster(tmp_path: Path) -> None:
    """Each target the join waited for is read as the member the roster places there, found by its node id.

    The two members are leaves among others, listed after a leaf on a relay,
    and each is reached differently, so a reading that took the first leaf, or
    one member's path for the other's, reads wrong. The interface's MTU and the
    configured one differ, so a reading that printed one for the other shows
    it.
    """
    udm = _roster(conventions.overlay.MEMBER_UDM)
    homelab = _roster(conventions.overlay.MEMBER_HOMELAB)
    peers = [
        peer('0123456789', 'LEAF', 90, None),
        peer(udm.node_id, 'LEAF', 23, '192.0.2.1/21032'),
        peer('778cde7190', 'PLANET', 84, '192.0.2.66/9993'),
        peer(homelab.node_id, 'LEAF', 16, '[2001:db8::7]/21033', tunneled=True),
        peer('cafe04eba9', 'PLANET', 160, '[2001:db8::1]/9993', tunneled=True),
    ]
    network = {'nwid': conventions.overlay.NETWORK_ID, 'mtu': 2800, 'assignedAddresses': ['192.0.2.200/24']}
    bin_dir = zerotier_stand_ins(tmp_path, peers=peers, network=network, mtu=1280)
    targets = f'{udm.address}:22 {homelab.address}:22'

    done = process_sessions.run(
        [sys.executable, '-I', '-S', str(READING), 'reading', conventions.overlay.NETWORK_ID, '--every', targets],
        env={'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}'},
        text=True,
        timeout=30,
    )

    line = cast('str', done.stdout)
    assert done.returncode == 0, line
    assert line.startswith('zt-reading: '), line
    fields = dict(field.split('=', 1) for field in line.split()[1:])
    assert fields[udm.name] == 'DIRECT/23ms/ipv4', line
    assert fields[homelab.name] == 'RELAY/16ms/ipv6', line
    assert fields['roots'] == 'DIRECT/84ms/ipv4,RELAY/160ms/ipv6', line
    assert (fields['mtu'], fields['netconf']) == ('1280', '2800'), line
    assert addresses(line) == [], line


def test_the_members_a_run_dials_are_the_roster_entries_its_targets_or_its_routes_name() -> None:
    """A target is read as the member the roster places at its address, or as the next hop of the run's route to it.

    Every member is found at its own address, so a selection that knew only
    the members today's runs dial misses one. A target no member holds is read
    as the member its route goes through -- a member other than the gateway
    here, so a reading that assumed the gateway for every routed target reads
    the wrong one -- and as none when no route carries it. A member two
    targets name is read once, in the order the targets name it. Of two
    routes that hold a target, the one with the longer prefix is its route, as
    the kernel picks it.
    """
    roster = conventions.overlay.ROSTER
    for entry in roster:
        assert zt_reading.Inputs('n', every=f'{entry.address}:22').dialed() == [entry], entry.name
    homelab = conventions.overlay.member(conventions.overlay.MEMBER_HOMELAB)
    routed = zt_reading.Inputs('n', any_of='192.0.2.7:80 192.0.2.8:80', routes=f'192.0.2.0/29 via {homelab.address}')
    unrouted = zt_reading.Inputs('n', every='192.0.2.7:80')
    first, second = roster[0], roster[1]
    twice = zt_reading.Inputs('n', every=f'{second.address}:22 {first.address}:22', any_of=f'{second.address}:443')

    assert routed.dialed() == [homelab]
    assert unrouted.dialed() == []
    assert twice.dialed() == [second, first]
    # Routes that overlap: the target goes the way of the longest prefix
    # holding it, whichever is listed first.
    udm = conventions.overlay.member(conventions.overlay.MEMBER_UDM)
    overlapping = f'192.0.2.0/24 via {homelab.address}\n192.0.2.7/32 via {udm.address}'
    assert zt_reading.Inputs('n', every='192.0.2.7:80', routes=overlapping).dialed() == [udm]


class _Exited(BaseException):
    """The process exit the cut handler makes, raised instead so the case outlives it."""


@pytest.mark.parametrize('cut', [False, True], ids=['whole', 'cut'])
def test_each_line_the_reading_prints_carries_no_address(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], cut: bool
) -> None:
    """Both ways a reading prints its line pass the filter: once it has finished, and when the step's `timeout` cuts it short.

    No field the reading takes today holds an address; the case has a reading
    take fields that would, and then end, or be signalled as `timeout` signals
    it, which runs the handler the reading installed for that.
    """
    handlers: dict[int, Callable[[int, object], None]] = {}

    def installed(number: int, handler: Callable[[int, object], None]) -> None:
        handlers[number] = handler

    monkeypatch.setattr(zt_reading.signal, 'signal', installed)

    def exit_(code: int) -> None:
        raise _Exited(code)

    monkeypatch.setattr(zt_reading.os, '_exit', exit_)

    def leaking(_runner: zt_reading.Runner, _inputs: zt_reading.Inputs, taken: zt_reading.Reading) -> None:
        taken.fields.update({'member': 'ci-dns', 'peer': '192.0.2.1:9993', 'path': '[2001:db8::1]:9993'})
        if cut:
            handlers[signal.SIGTERM](signal.SIGTERM, None)

    monkeypatch.setattr(zt_reading, 'reading', leaking)
    with pytest.raises(_Exited) if cut else contextlib.nullcontext():
        _ = zt_reading.take(zt_reading.RUNNER, lambda: zt_reading.Inputs('n'), zt_reading.Reading())

    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith('zt-reading: member=ci-dns '), line
    assert line.endswith(' cut=timeout') == cut, line
    assert addresses(line) == [], line


@pytest.mark.parametrize('command', ['reading', 'again'])
def test_a_reading_ended_by_the_steps_timeout_prints_what_it_had(tmp_path: Path, command: str) -> None:
    """The step's `timeout` ends a reading wedged in a wait, and the line still prints, marked as cut, under its own label.

    The stand-in for `sudo` answers the peer listing and then never answers
    the network listing, nor runs what would bound it, as with a command its
    bound cannot end; the case signals the reading once the stand-in has been
    asked for it, as `timeout` would. The join's reading keeps its inputs
    in a file, and the one a failing job takes again reads them back from it.
    """
    asked = tmp_path / 'asked'
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    peers = [peer('778cde7190', 'PLANET', 84, '192.0.2.66/9993')]
    (bin_dir / 'sudo').write_text(
        f'#!/bin/sh\ncase "$*" in *" peers") exec printf %s \'{json.dumps(peers)}\';; esac\ntouch {asked}\nexec sleep 30\n'
    )
    (bin_dir / 'sudo').chmod(0o755)
    kept = tmp_path / 'kept.json'
    target = f'{conventions.overlay.UDM}:22'
    network = conventions.overlay.NETWORK_ID
    reading = [*('reading', network, '--every', target), *('--keep', str(kept))]
    if command == 'again':
        # The join's own reading, which keeps its inputs before it reads,
        # against a daemon that refuses every command.
        refusing = tmp_path / 'refusing'
        refusing.mkdir()
        (refusing / 'sudo').write_text('#!/bin/sh\nexit 64\n')
        (refusing / 'sudo').chmod(0o755)
        _ = process_sessions.run(
            [sys.executable, '-I', '-S', str(READING), *reading],
            env={'PATH': f'{refusing}{os.pathsep}{os.environ["PATH"]}'},
            text=True,
            timeout=60,
        )
    argv = [sys.executable, '-I', '-S', str(READING), *(reading if command == 'reading' else ['again', str(kept)])]
    environment = {'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}'}
    with process_sessions.started(argv, env=environment, stdout=subprocess.PIPE, text=True) as process:
        _ = waiting.until(asked.exists, 'the reading asks for the network listing', within=20)
        os.kill(process.pid, signal.SIGTERM)
        stdout, _ = process.communicate(timeout=20)

    label = 'zt-reading' if command == 'reading' else r'zt-reading\(at-failure\)'
    assert re.fullmatch(rf'{label}: roots=DIRECT/84ms/ipv4 udm=absent cut=timeout\n', stdout), stdout


def test_install_subcommand_runs_under_isolated_stdlib_python() -> None:
    """`install` runs under `python3 -I -S` with no project venv, refusing an empty deadline before touching the host."""
    done = process_sessions.run(
        [
            sys.executable,
            '-I',
            '-S',
            str(READING),
            'install',
            '--version',
            '1.16.2',
            '--suite',
            'resolute',
            '--fingerprint',
            '74A5E9C458E1A431F1DA57A71657198823E52A61',
            '--repo',
            'https://download.zerotier.com/debian/resolute',
            '--deadline',
            '',
        ],
        text=True,
        timeout=30,
    )

    assert done.returncode == 1, done.stdout + done.stderr
    assert re.fullmatch(r'::error::.*\bclock\b.*\n', cast('str', done.stdout)), done.stdout
