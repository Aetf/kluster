"""`kluster-ddns` and its Pulumi component: netlink parsing, reconciliation timers, backoff, token hygiene, and wiring.

All reconciliation tests run using an injected monotonic clock, synthetic
rtnetlink wire frames, and an in-memory Cloudflare API stand-in rather than
wall-clock sleeps.
"""

from __future__ import annotations

import ast
import errno
import http.client
import http.server
import io
import json
import logging
import os
import socket
import struct
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, IPv6Network
from pathlib import Path
from typing import Any

import invented_hosts
import local_server
import process_sessions
import pytest
import pytest_asyncio
from device_places import DEVICE_DIRECTORY, DEVICE_FILE
from mock_monitor import Recorder, declaring, run_under_backstop

import kluster.components.gateway.ddns as ddns
import kluster.components.gateway.ddns_program as ddns_program
import kluster.components.gateway.persistence as persistence
from kluster import conventions
from kluster.components import gateway
from kluster.providers.device_files import provider
from kluster.scripts.credentials import derived

ROOT = Path(__file__).resolve().parent.parent

#: How long the type check of the one program may take: a stop-loss, below the
#: case bound, over a run of a few seconds.
CHECK_TIMEOUT = 45

ZONE = conventions.ZONE_SHORT
ZONE_ID = 'zone-id-short'
WAN = 'eth8'
BR_CLUSTER = 'br7'
BR_LAN = 'br0'
FRONT = conventions.hosts.WORKER.public_name
FRONT_MAC = conventions.HOMELAB_NODE_MAC
HOST_NAME = 'alpha.ucw.phd'
HOST_MAC = '02:00:5e:00:00:a1'
WAN_V4 = '203.0.113.7'
WAN_V4_NEXT = '203.0.113.42'
PREFIX_A = IPv6Network('2001:db8:83:1713::/64')
PREFIX_B = IPv6Network('2001:db8:84:2003::/64')
PREFIX_C = IPv6Network('2001:db8:85:3003::/64')
PREFIX_LAN = IPv6Network('2001:db8:83:1710::/64')
ULA_PREFIX = IPv6Network('fd1a:665f:8bcb:70::/64')


def _front_v6(prefix: IPv6Network) -> str:
    return str(conventions.eui64_address(prefix, FRONT_MAC))


def _host_v6(prefix: IPv6Network) -> str:
    return str(conventions.eui64_address(prefix, HOST_MAC))


# ---------------------------------------------------------------------------
# Synthetic rtnetlink frame builders
# ---------------------------------------------------------------------------


def _align4(size: int) -> int:
    return (size + 3) & ~3


def _pack_rta(rta_type: int, payload: bytes) -> bytes:
    raw = struct.pack('=HH', 4 + len(payload), rta_type) + payload
    return raw + b'\x00' * (_align4(len(raw)) - len(raw))


def _pack_nlmsg(nlmsg_type: int, payload: bytes, *, flags: int = 0, seq: int = 0, pid: int = 0) -> bytes:
    header = struct.pack('=IHHII', 16 + len(payload), nlmsg_type, flags, seq, pid)
    raw = header + payload
    return raw + b'\x00' * (_align4(len(raw)) - len(raw))


def _pack_addr_msg(
    nlmsg_type: int,
    *,
    ifindex: int,
    address: IPv4Address | IPv6Address,
    prefixlen: int,
    scope: int = ddns_program.RT_SCOPE_UNIVERSE,
    ifa_flags: int = 0,
    ext_flags: int | None = None,
    local: IPv4Address | IPv6Address | None = None,
    preferred_lft: int | None = None,
    valid_lft: int = 86400,
    cstamp: int = 100,
    seq: int = 0,
) -> bytes:
    family = socket.AF_INET if isinstance(address, IPv4Address) else socket.AF_INET6
    body = bytearray(struct.pack('=BBBBI', family, prefixlen, ifa_flags & 0xFF, scope, ifindex))
    body.extend(_pack_rta(ddns_program.IFA_ADDRESS, address.packed))
    if local is not None:
        body.extend(_pack_rta(ddns_program.IFA_LOCAL, local.packed))
    if ext_flags is not None:
        body.extend(_pack_rta(ddns_program.IFA_FLAGS, struct.pack('=I', ext_flags)))
    if preferred_lft is not None:
        body.extend(
            _pack_rta(ddns_program.IFA_CACHEINFO, struct.pack('=IIII', preferred_lft, valid_lft, cstamp, cstamp))
        )
    return _pack_nlmsg(nlmsg_type, bytes(body), seq=seq)


# ---------------------------------------------------------------------------
# Deterministic clock and in-memory Cloudflare API stand-in
# ---------------------------------------------------------------------------


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class FakeCloudflare:
    zone_id: str = ZONE_ID
    zone_name: str = ZONE
    records: dict[str, ddns_program.DnsRecord] = field(default_factory=dict)
    calls: list[tuple[str, Any]] = field(default_factory=list)
    fail_zone: list[Exception] = field(default_factory=list)
    fail_list: list[Exception] = field(default_factory=list)
    fail_write: list[Exception] = field(default_factory=list)
    fail_after_write: list[Exception] = field(default_factory=list)
    _next_id: int = 1

    def seed(self, *records: ddns_program.DnsRecord) -> None:
        for rec in records:
            self.records[rec.record_id] = rec

    def _pop_error(self, queue: list[Exception]) -> None:
        if queue:
            raise queue.pop(0)

    def get_zone_id(self, zone: str) -> str:
        self.calls.append(('get_zone_id', zone))
        self._pop_error(self.fail_zone)
        if zone != self.zone_name:
            raise ddns_program.CloudflareError(f'unknown zone {zone}')
        return self.zone_id

    def list_records(self, zone_id: str, name: str) -> list[ddns_program.DnsRecord]:
        self.calls.append(('list_records', name))
        assert zone_id == self.zone_id
        self._pop_error(self.fail_list)
        return [rec for rec in self.records.values() if rec.name == name]

    def create_record(
        self,
        zone_id: str,
        *,
        record_type: ddns_program.RecordType,
        name: str,
        content: str,
        ttl: int,
        proxied: bool,
    ) -> ddns_program.DnsRecord:
        self.calls.append(('create_record', (name, record_type, content, ttl, proxied)))
        assert zone_id == self.zone_id
        self._pop_error(self.fail_write)
        rec = ddns_program.DnsRecord(
            record_id=f'rec-{self._next_id}',
            record_type=record_type,
            name=name,
            content=content,
            ttl=ttl,
            proxied=proxied,
        )
        self._next_id += 1
        self.records[rec.record_id] = rec
        return rec

    def update_record(
        self,
        zone_id: str,
        record_id: str,
        *,
        record_type: ddns_program.RecordType,
        name: str,
        content: str,
        ttl: int,
        proxied: bool,
    ) -> ddns_program.DnsRecord:
        self.calls.append(('update_record', (record_id, name, record_type, content, ttl, proxied)))
        assert zone_id == self.zone_id
        self._pop_error(self.fail_write)
        if record_id not in self.records:
            raise ddns_program.CloudflareError(f'missing record {record_id}')
        rec = ddns_program.DnsRecord(
            record_id=record_id,
            record_type=record_type,
            name=name,
            content=content,
            ttl=ttl,
            proxied=proxied,
        )
        self.records[record_id] = rec
        self._pop_error(self.fail_after_write)
        return rec

    def delete_record(self, zone_id: str, record_id: str) -> None:
        self.calls.append(('delete_record', record_id))
        assert zone_id == self.zone_id
        self._pop_error(self.fail_write)
        if record_id not in self.records:
            raise ddns_program.CloudflareError(f'missing record {record_id}')
        del self.records[record_id]

    def by_slot(self, name: str, rtype: ddns_program.RecordType) -> list[ddns_program.DnsRecord]:
        return [rec for rec in self.records.values() if rec.name == name and rec.record_type == rtype]


def _config(*targets: ddns_program.Target) -> ddns_program.Config:
    chosen = targets or (ddns_program.Target(name=FRONT, bridge=BR_CLUSTER, mac=FRONT_MAC),)
    return ddns_program.Config(zone=ZONE, wan_interface=WAN, ttl=conventions.ANCHOR_TTL, targets=chosen)


def _table(
    *,
    wan_v4: str | None = WAN_V4,
    bridges: Mapping[str, Iterable[tuple[IPv6Address, int, int, int | None, int]]] | None = None,
) -> ddns_program.AddressTable:
    records: list[ddns_program.AddrRecord] = []
    if wan_v4 is not None:
        records.append(
            ddns_program.AddrRecord(
                interface=WAN,
                family=socket.AF_INET,
                address=IPv4Address(wan_v4),
                prefixlen=24,
                scope=ddns_program.RT_SCOPE_UNIVERSE,
                flags=0,
                preferred_lft=3600,
                cstamp=10,
            )
        )
    for bridge, entries in (bridges or {}).items():
        for addr, prefixlen, flags, preferred_lft, cstamp in entries:
            records.append(
                ddns_program.AddrRecord(
                    interface=bridge,
                    family=socket.AF_INET6,
                    address=addr,
                    prefixlen=prefixlen,
                    scope=ddns_program.RT_SCOPE_UNIVERSE,
                    flags=flags,
                    preferred_lft=preferred_lft,
                    cstamp=cstamp,
                )
            )
    return ddns_program.AddressTable(records)


def _gua(
    prefix: IPv6Network, *, flags: int = 0, preferred_lft: int | None = 14400, cstamp: int = 100
) -> tuple[IPv6Address, int, int, int | None, int]:
    return (IPv6Address(int(prefix.network_address) + 1), prefix.prefixlen, flags, preferred_lft, cstamp)


# ---------------------------------------------------------------------------
# 1. Standalone stdlib-only & EUI-64 parity invariants
# ---------------------------------------------------------------------------


def test_ddns_program_imports_only_the_standard_library() -> None:
    """`kluster-ddns` runs directly on the gateway's system Python 3 with no third-party or repository packages."""
    tree = ast.parse(Path(ddns_program.__file__).read_text())
    imported = {
        name.split('.')[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ''])
    }
    assert imported <= set(sys.stdlib_module_names) | {'__future__'}


def test_the_program_uses_nothing_newer_than_the_python_the_device_is_asked_for() -> None:
    """The program type-checks at `PYTHON_MIN_MINOR`, its syntax and what it takes from the standard library alike.

    The gate's own check reads it at the interpreter the project runs on, which
    is later than the device's, and so are the cases that run it here.
    """
    device = f'3.{gateway.PYTHON_MIN_MINOR}'
    program = Path(ddns_program.__file__)
    checked = process_sessions.run(
        [
            *(sys.executable, '-m', 'basedpyright', '--pythonpath', sys.executable),
            *('--pythonversion', device, str(program)),
        ],
        cwd=ROOT,
        text=True,
        timeout=CHECK_TIMEOUT,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_eui64_derivation_matches_conventions_across_declared_hosts() -> None:
    """The standalone program's EUI-64 derivation agrees with `conventions.eui64_address` on every DDNS host MAC."""
    macs = [host.at.mac for host in invented_hosts.DDNS_HOSTS]
    for mac in macs:
        iid = ddns_program.eui64_iid(mac)
        assert ddns_program.eui64_address(PREFIX_A, iid) == conventions.eui64_address(PREFIX_A, mac)

    with pytest.raises(ValueError, match='not a MAC'):
        _ = ddns_program.eui64_iid('not-a-mac')
    with pytest.raises(ValueError, match='not a /64'):
        _ = ddns_program.eui64_address(IPv6Network('2001:db8:83:1710::/60'), ddns_program.eui64_iid(FRONT_MAC))


# ---------------------------------------------------------------------------
# 2. Netlink wire encoding/decoding and address selection
# ---------------------------------------------------------------------------


def test_netlink_getaddr_request_and_message_decoding() -> None:
    """`RTM_GETADDR` request headers and concatenated `RTM_NEWADDR`/`RTM_DELADDR`/`NLMSG_DONE`/`NLMSG_ERROR` packets."""
    request = ddns_program.build_getaddr_request(7)
    nlmsg_len, nlmsg_type, nlmsg_flags, nlmsg_seq, nlmsg_pid = struct.unpack_from('=IHHII', request, 0)
    assert nlmsg_len == len(request) == 24
    assert nlmsg_type == ddns_program.RTM_GETADDR
    assert nlmsg_flags == (ddns_program.NLM_F_REQUEST | ddns_program.NLM_F_DUMP)
    assert nlmsg_seq == 7
    assert nlmsg_pid == 0

    peer_v4 = IPv4Address('198.51.100.1')
    local_v4 = IPv4Address(WAN_V4)
    bridge_v6 = IPv6Address('2001:db8:83:1713::1')
    packet = b''.join(
        (
            _pack_nlmsg(ddns_program.NLMSG_NOOP, b''),
            _pack_addr_msg(
                ddns_program.RTM_NEWADDR,
                ifindex=2,
                address=peer_v4,
                local=local_v4,
                prefixlen=32,
                seq=7,
            ),
            _pack_addr_msg(
                ddns_program.RTM_NEWADDR,
                ifindex=9,
                address=bridge_v6,
                prefixlen=64,
                ifa_flags=0,
                ext_flags=ddns_program.IFA_F_DEPRECATED | 0x200,
                preferred_lft=0,
                cstamp=555,
                seq=7,
            ),
            _pack_addr_msg(
                ddns_program.RTM_DELADDR,
                ifindex=9,
                address=bridge_v6,
                prefixlen=64,
                seq=0,
            ),
            _pack_nlmsg(ddns_program.NLMSG_ERROR, struct.pack('=i', -13), seq=7),
            _pack_nlmsg(ddns_program.NLMSG_DONE, b'\x00\x00\x00\x00', seq=7),
        )
    )

    messages = ddns_program.parse_netlink_messages(packet)
    assert len(messages) == 5
    new_v4, new_v6, del_v6, err_msg, done_msg = messages

    assert isinstance(new_v4, ddns_program.AddrEvent)
    assert new_v4.kind == 'new'
    # IFA_LOCAL wins over IFA_ADDRESS on point-to-point interfaces.
    assert new_v4.address == local_v4
    assert new_v4.ifindex == 2

    assert isinstance(new_v6, ddns_program.AddrEvent)
    assert new_v6.kind == 'new'
    assert new_v6.address == bridge_v6
    # 32-bit IFA_FLAGS overrides 8-bit ifa_flags.
    assert new_v6.flags == (ddns_program.IFA_F_DEPRECATED | 0x200)
    assert new_v6.preferred_lft == 0
    assert new_v6.cstamp == 555

    assert isinstance(del_v6, ddns_program.AddrEvent)
    assert del_v6.kind == 'del'
    assert del_v6.address == bridge_v6

    assert err_msg == ddns_program.NetlinkError(seq=7, code=-13)
    assert done_msg == ddns_program.DumpDone(seq=7)


def test_select_wan_ipv4_prefers_primary_global_and_ignores_non_global() -> None:
    table = ddns_program.AddressTable(
        [
            ddns_program.AddrRecord(
                WAN, socket.AF_INET, IPv4Address('127.0.0.1'), 8, ddns_program.RT_SCOPE_UNIVERSE, 0, None, 0
            ),
            ddns_program.AddrRecord(
                WAN, socket.AF_INET, IPv4Address('169.254.1.1'), 16, ddns_program.RT_SCOPE_UNIVERSE, 0, None, 0
            ),
            ddns_program.AddrRecord(WAN, socket.AF_INET, IPv4Address('203.0.113.1'), 24, 253, 0, None, 0),
            ddns_program.AddrRecord(
                WAN,
                socket.AF_INET,
                IPv4Address('203.0.113.2'),
                24,
                ddns_program.RT_SCOPE_UNIVERSE,
                ddns_program.IFA_F_SECONDARY,
                None,
                0,
            ),
            ddns_program.AddrRecord(
                WAN, socket.AF_INET, IPv4Address(WAN_V4), 24, ddns_program.RT_SCOPE_UNIVERSE, 0, None, 0
            ),
        ]
    )
    assert ddns_program.select_wan_ipv4(table, WAN) == WAN_V4


def test_select_target_ipv6_filters_non_preferred_and_non_global_prefixes() -> None:
    """ULA, link-local, deprecated, zero-preferred-lifetime, tentative, DADFAILED and non-/64 entries are skipped."""
    target = ddns_program.Target(name=FRONT, bridge=BR_CLUSTER, mac=FRONT_MAC)

    # Each rejected condition alone yields None, even with high preferred_lft / cstamp.
    rejected_solo: list[tuple[IPv6Address, int, int, int | None, int]] = [
        _gua(PREFIX_A, flags=ddns_program.IFA_F_DEPRECATED, preferred_lft=99999, cstamp=999),
        _gua(PREFIX_A, flags=ddns_program.IFA_F_TENTATIVE, preferred_lft=99999, cstamp=999),
        _gua(PREFIX_A, flags=ddns_program.IFA_F_DADFAILED, preferred_lft=99999, cstamp=999),
        _gua(PREFIX_A, preferred_lft=0, cstamp=999),
        _gua(ULA_PREFIX, preferred_lft=99999, cstamp=999),
        (IPv6Address('fe80::1'), 64, 0, 99999, 999),
        (IPv6Address('ff02::1'), 64, 0, 99999, 999),
        (IPv6Address('2001:db8:83:1710::1'), 60, 0, 99999, 999),
    ]
    for entry in rejected_solo:
        assert ddns_program.select_target_ipv6(_table(bridges={BR_CLUSTER: [entry]}), target) is None

    # Every rejected entry carries higher preferred_lft/cstamp than PREFIX_B so
    # dropping any single guard would let a rejected entry win over PREFIX_B.
    table = _table(
        bridges={
            BR_CLUSTER: [
                _gua(ULA_PREFIX, preferred_lft=99999, cstamp=999),
                (IPv6Address('fe80::1'), 64, 0, 99999, 999),
                (IPv6Address('ff02::1'), 64, 0, 99999, 999),
                (IPv6Address('2001:db8:83:1710::1'), 60, 0, 99999, 999),
                _gua(PREFIX_A, flags=ddns_program.IFA_F_DEPRECATED, preferred_lft=99999, cstamp=999),
                _gua(IPv6Network('2001:db8:83:1711::/64'), preferred_lft=0, cstamp=999),
                _gua(
                    IPv6Network('2001:db8:83:1712::/64'),
                    flags=ddns_program.IFA_F_TENTATIVE,
                    preferred_lft=99999,
                    cstamp=999,
                ),
                _gua(
                    IPv6Network('2001:db8:83:1714::/64'),
                    flags=ddns_program.IFA_F_DADFAILED,
                    preferred_lft=99999,
                    cstamp=999,
                ),
                _gua(PREFIX_B, preferred_lft=14400, cstamp=200),
            ]
        }
    )
    assert ddns_program.select_target_ipv6(table, target) == _front_v6(PREFIX_B)

    # When two preferred global /64s overlap, the longer preferred_lft wins even with a lower cstamp.
    overlap = _table(
        bridges={
            BR_CLUSTER: [
                _gua(PREFIX_A, preferred_lft=300, cstamp=500),
                _gua(PREFIX_B, preferred_lft=14400, cstamp=200),
            ]
        }
    )
    assert ddns_program.select_target_ipv6(overlap, target) == _front_v6(PREFIX_B)

    # Equal preferred_lft breaks ties by newest cstamp.
    tied_pref = _table(
        bridges={
            BR_CLUSTER: [
                _gua(PREFIX_A, preferred_lft=14400, cstamp=100),
                _gua(PREFIX_B, preferred_lft=14400, cstamp=200),
            ]
        }
    )
    assert ddns_program.select_target_ipv6(tied_pref, target) == _front_v6(PREFIX_B)


class _FakeNetlinkSocket:
    def __init__(self, initial: list[bytes | Exception], on_dump: Callable[[int], list[bytes | Exception]]) -> None:
        self._r, self._w = os.pipe()
        _ = os.write(self._w, b'1')
        self.queue: list[bytes | Exception] = list(initial)
        self._on_dump = on_dump
        self.sent_seqs: list[int] = []

    def fileno(self) -> int:
        return self._r

    def recv(self, bufsize: int, /) -> bytes:
        _ = bufsize
        if not self.queue:
            raise BlockingIOError
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def sendall(self, data: bytes, /) -> None:
        _, _, _, seq, _ = struct.unpack_from('=IHHII', data, 0)
        self.sent_seqs.append(seq)
        self.queue.extend(self._on_dump(seq))

    def close(self) -> None:
        os.close(self._r)
        os.close(self._w)


def test_netlink_watcher_enobufs_drains_stale_packets_and_restarts_dump() -> None:
    """`ENOBUFS` discards stale pre-dump notifications before `RTM_GETADDR` and restarts if overflow hits mid-dump."""
    prefix_a_addr = IPv6Address(int(PREFIX_A.network_address) + 1)
    prefix_b_addr = IPv6Address(int(PREFIX_B.network_address) + 1)
    prefix_c_addr = IPv6Address(int(PREFIX_C.network_address) + 1)

    # Case 1: drain_events() catches ENOBUFS while a stale seq=0 RTM_NEWADDR for PREFIX_A
    # (whose RTM_DELADDR was dropped) still sits in the socket receive buffer.
    stale_newaddr = _pack_addr_msg(
        ddns_program.RTM_NEWADDR, ifindex=9, address=prefix_a_addr, prefixlen=64, preferred_lft=99999, seq=0
    )

    def on_dump_after_overflow(seq: int) -> list[bytes | Exception]:
        return [
            _pack_addr_msg(
                ddns_program.RTM_NEWADDR, ifindex=9, address=prefix_b_addr, prefixlen=64, preferred_lft=14400, seq=seq
            ),
            # Live multicast event arriving after RTM_GETADDR is still preserved after DumpDone.
            _pack_addr_msg(
                ddns_program.RTM_NEWADDR, ifindex=9, address=prefix_c_addr, prefixlen=64, preferred_lft=300, seq=0
            ),
            _pack_nlmsg(ddns_program.NLMSG_DONE, b'', seq=seq),
        ]

    sock1 = _FakeNetlinkSocket(
        [OSError(errno.ENOBUFS, 'No buffer space available'), stale_newaddr],
        on_dump=on_dump_after_overflow,
    )
    watcher1 = ddns_program.NetlinkWatcher(
        ifindex_resolver=lambda idx: BR_CLUSTER if idx == 9 else None,
        initial_interfaces=lambda: [(9, BR_CLUSTER)],
        sock=sock1,
    )
    try:
        assert watcher1.drain_events() is True
        assert sock1.sent_seqs == [1]
        addrs = {rec.address for rec in watcher1.table.for_interface(BR_CLUSTER, family=socket.AF_INET6)}
        assert addrs == {prefix_b_addr, prefix_c_addr}
        assert prefix_a_addr not in addrs
    finally:
        watcher1.close()

    # Case 2: ENOBUFS occurs mid-dump on seq=1, with a stale seq=0 packet behind it
    # and a straggler seq=1 packet arriving during seq=2; dump() restarts cleanly.
    def on_dump_mid_overflow(seq: int) -> list[bytes | Exception]:
        if seq == 1:
            return [
                _pack_addr_msg(
                    ddns_program.RTM_NEWADDR,
                    ifindex=9,
                    address=prefix_a_addr,
                    prefixlen=64,
                    preferred_lft=99999,
                    seq=1,
                ),
                OSError(errno.ENOBUFS, 'No buffer space available'),
                stale_newaddr,
            ]
        return [
            # Straggler from aborted dump seq=1 must not replay onto dump seq=2.
            _pack_addr_msg(
                ddns_program.RTM_NEWADDR, ifindex=9, address=prefix_a_addr, prefixlen=64, preferred_lft=99999, seq=1
            ),
            _pack_addr_msg(
                ddns_program.RTM_NEWADDR, ifindex=9, address=prefix_b_addr, prefixlen=64, preferred_lft=14400, seq=seq
            ),
            _pack_nlmsg(ddns_program.NLMSG_DONE, b'', seq=seq),
        ]

    sock2 = _FakeNetlinkSocket([], on_dump=on_dump_mid_overflow)
    watcher2 = ddns_program.NetlinkWatcher(
        ifindex_resolver=lambda idx: BR_CLUSTER if idx == 9 else None,
        initial_interfaces=lambda: [(9, BR_CLUSTER)],
        sock=sock2,
    )
    try:
        table = watcher2.dump()
        assert sock2.sent_seqs == [1, 2]
        addrs = {rec.address for rec in table.for_interface(BR_CLUSTER, family=socket.AF_INET6)}
        assert addrs == {prefix_b_addr}
    finally:
        watcher2.close()


# ---------------------------------------------------------------------------
# 3. Reconciler behavior: steady state, CRUD, debounce, grace, flaps, backoff
# ---------------------------------------------------------------------------


def test_steady_state_makes_zero_cloudflare_api_calls() -> None:
    """Once confirmed state matches kernel state (canonical IPv6 equal), steady state makes zero API calls."""
    clock = FakeClock()
    cf = FakeCloudflare()
    # Seed an uncanonicalized IPv6 representation to verify canonical equality avoids spurious PUTs.
    expanded_v6 = IPv6Address(_front_v6(PREFIX_A)).exploded
    cf.seed(
        ddns_program.DnsRecord('a-1', 'A', FRONT, WAN_V4, conventions.ANCHOR_TTL, False),
        ddns_program.DnsRecord('aaaa-1', 'AAAA', FRONT, expanded_v6, conventions.ANCHOR_TTL, False),
    )
    rec = ddns_program.Reconciler(_config(), cf, clock=clock)
    table = _table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]})

    rec.initialize(table)

    # Bootstrap resolved the zone and listed the target once, and made zero writes.
    assert [op for op, _ in cf.calls] == ['get_zone_id', 'list_records']
    assert rec.next_deadline() is None

    # Repeated RA refreshes and step ticks make zero API calls.
    cf.calls.clear()
    clock.advance(3600)
    rec.on_addresses(table)
    rec.step()
    assert cf.calls == []
    assert rec.next_deadline() is None


def test_initial_reconcile_creates_missing_records_with_proxied_false_and_configured_ttl() -> None:
    clock = FakeClock()
    cf = FakeCloudflare()
    targets = (
        ddns_program.Target(name=FRONT, bridge=BR_CLUSTER, mac=FRONT_MAC),
        ddns_program.Target(name=HOST_NAME, bridge=BR_LAN, mac=HOST_MAC),
    )
    rec = ddns_program.Reconciler(_config(*targets), cf, clock=clock)
    table = _table(bridges={BR_CLUSTER: [_gua(PREFIX_A)], BR_LAN: [_gua(PREFIX_LAN)]})

    rec.initialize(table)

    assert [(r.content, r.ttl, r.proxied) for r in cf.by_slot(FRONT, 'A')] == [(WAN_V4, conventions.ANCHOR_TTL, False)]
    assert [(r.content, r.ttl, r.proxied) for r in cf.by_slot(FRONT, 'AAAA')] == [
        (_front_v6(PREFIX_A), conventions.ANCHOR_TTL, False)
    ]
    assert [(r.content, r.ttl, r.proxied) for r in cf.by_slot(HOST_NAME, 'A')] == [
        (WAN_V4, conventions.ANCHOR_TTL, False)
    ]
    assert [(r.content, r.ttl, r.proxied) for r in cf.by_slot(HOST_NAME, 'AAAA')] == [
        (_host_v6(PREFIX_LAN), conventions.ANCHOR_TTL, False)
    ]
    assert rec.next_deadline() is None


def test_reconcile_updates_in_place_preserving_record_id_and_deletes_duplicates() -> None:
    """An existing record is updated via PUT (same id), wrong proxied/TTL is repaired, and duplicates are deleted."""
    clock = FakeClock()
    cf = FakeCloudflare()
    cf.seed(
        ddns_program.DnsRecord('keep-a', 'A', FRONT, '203.0.113.9', 1, True),
        ddns_program.DnsRecord('dup-a', 'A', FRONT, '203.0.113.10', 300, False),
        ddns_program.DnsRecord('keep-v6', 'AAAA', FRONT, _front_v6(PREFIX_A), 600, True),
        ddns_program.DnsRecord('dup-v6', 'AAAA', FRONT, _front_v6(PREFIX_B), 300, False),
    )
    rec = ddns_program.Reconciler(_config(), cf, clock=clock)

    rec.initialize(_table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))

    (a_rec,) = cf.by_slot(FRONT, 'A')
    (aaaa_rec,) = cf.by_slot(FRONT, 'AAAA')
    assert a_rec == ddns_program.DnsRecord('keep-a', 'A', FRONT, WAN_V4, conventions.ANCHOR_TTL, False)
    assert aaaa_rec == ddns_program.DnsRecord(
        'keep-v6', 'AAAA', FRONT, _front_v6(PREFIX_A), conventions.ANCHOR_TTL, False
    )
    assert not any(op == 'create_record' for op, _ in cf.calls)
    assert ('delete_record', 'dup-a') in cf.calls
    assert ('delete_record', 'dup-v6') in cf.calls


def test_ipv6_debounce_delays_writes_and_cancels_on_revert() -> None:
    """Bridge IPv6 changes wait out the 10 s debounce, reset on rapid churn, and cancel cleanly on revert."""
    clock = FakeClock()
    cf = FakeCloudflare()
    cf.seed(
        ddns_program.DnsRecord('a-1', 'A', FRONT, WAN_V4, conventions.ANCHOR_TTL, False),
        ddns_program.DnsRecord('aaaa-1', 'AAAA', FRONT, _front_v6(PREFIX_A), conventions.ANCHOR_TTL, False),
    )
    rec = ddns_program.Reconciler(_config(), cf, clock=clock, ipv6_debounce=10.0)
    rec.initialize(_table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    cf.calls.clear()

    # Prefix rotates: old deprecated, new preferred.
    rotated = _table(
        bridges={
            BR_CLUSTER: [
                _gua(PREFIX_A, flags=ddns_program.IFA_F_DEPRECATED, preferred_lft=0),
                _gua(PREFIX_B, preferred_lft=14400),
            ]
        }
    )
    rec.on_addresses(rotated)
    assert cf.calls == []
    assert rec.next_deadline() == pytest.approx(clock.now + 10.0)

    # Just before debounce elapses: still no write.
    clock.advance(9.9)
    rec.step()
    assert cf.calls == []

    # Rapid churn to PREFIX_C resets the debounce window.
    rec.on_addresses(_table(bridges={BR_CLUSTER: [_gua(PREFIX_C)]}))
    assert rec.next_deadline() == pytest.approx(clock.now + 10.0)

    # Reverting back to PREFIX_A before the window expires cancels the write completely.
    clock.advance(5.0)
    rec.on_addresses(_table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert rec.next_deadline() is None
    clock.advance(30.0)
    rec.step()
    assert cf.calls == []

    # Now rotate to PREFIX_B and let the full 10.0 s elapse -> single in-place PUT preserving record id.
    rec.on_addresses(rotated)
    clock.advance(10.0)
    rec.step()
    assert cf.calls == [
        ('update_record', ('aaaa-1', FRONT, 'AAAA', _front_v6(PREFIX_B), conventions.ANCHOR_TTL, False))
    ]
    assert rec.next_deadline() is None


def test_ipv6_absence_waits_grace_then_deletes_while_recovery_cancels() -> None:
    """Missing global /64 waits 60 s grace before deleting AAAA; recovering in time cancels deletion."""
    clock = FakeClock()
    cf = FakeCloudflare()
    cf.seed(
        ddns_program.DnsRecord('a-1', 'A', FRONT, WAN_V4, conventions.ANCHOR_TTL, False),
        ddns_program.DnsRecord('aaaa-1', 'AAAA', FRONT, _front_v6(PREFIX_A), conventions.ANCHOR_TTL, False),
    )
    rec = ddns_program.Reconciler(_config(), cf, clock=clock, ipv6_debounce=10.0, ipv6_absence_grace=60.0)
    rec.initialize(_table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    cf.calls.clear()

    # Bridge loses global /64 (only ULA left).
    no_v6 = _table(bridges={BR_CLUSTER: [_gua(ULA_PREFIX)]})
    rec.on_addresses(no_v6)
    assert cf.calls == []
    assert rec.next_deadline() == pytest.approx(clock.now + 60.0)

    # Unrelated event at +20 s must not reset the 60 s grace timer.
    clock.advance(20.0)
    rec.on_addresses(no_v6)
    assert rec.next_deadline() == pytest.approx(clock.now + 40.0)

    # Prefix returns at +50 s -> cancels deletion with zero API calls.
    clock.advance(30.0)
    rec.on_addresses(_table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert rec.next_deadline() is None
    clock.advance(120.0)
    rec.step()
    assert cf.calls == []

    # Sustained absence past 60 s deletes AAAA and leaves A intact.
    rec.on_addresses(no_v6)
    clock.advance(59.9)
    rec.step()
    assert cf.calls == []
    clock.advance(0.1)
    rec.step()
    assert cf.calls == [('delete_record', 'aaaa-1')]
    assert cf.by_slot(FRONT, 'AAAA') == []
    assert len(cf.by_slot(FRONT, 'A')) == 1
    assert rec.next_deadline() is None


def test_ipv4_wan_flap_leaves_a_record_untouched_and_resumes_on_new_address() -> None:
    """Transient WAN IPv4 loss never deletes A; regaining the same IP makes zero calls and a new IP updates via PUT."""
    clock = FakeClock()
    cf = FakeCloudflare()
    cf.seed(
        ddns_program.DnsRecord('a-1', 'A', FRONT, WAN_V4, conventions.ANCHOR_TTL, False),
        ddns_program.DnsRecord('aaaa-1', 'AAAA', FRONT, _front_v6(PREFIX_A), conventions.ANCHOR_TTL, False),
    )
    rec = ddns_program.Reconciler(_config(), cf, clock=clock)
    rec.initialize(_table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    cf.calls.clear()

    # WAN drops IPv4 for an hour -> A is untouched and no timer is armed.
    rec.on_addresses(_table(wan_v4=None, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert rec.next_deadline() is None
    clock.advance(3600.0)
    rec.step()
    assert cf.calls == []
    assert cf.by_slot(FRONT, 'A')[0].content == WAN_V4

    # Same IPv4 comes back -> zero writes.
    rec.on_addresses(_table(wan_v4=WAN_V4, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert cf.calls == []

    # New IPv4 leased -> immediate in-place PUT preserving record id.
    rec.on_addresses(_table(wan_v4=WAN_V4_NEXT, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert cf.calls == [('update_record', ('a-1', FRONT, 'A', WAN_V4_NEXT, conventions.ANCHOR_TTL, False))]


def test_cloudflare_failures_follow_capped_exponential_backoff_and_relist_on_recovery() -> None:
    """Bootstrap and write failures back off 30 -> 60 -> 120 -> 300 -> 300 s and re-list before retrying."""
    clock = FakeClock()
    cf = FakeCloudflare()
    cf.fail_zone = [
        ddns_program.CloudflareError('HTTP 500'),
        ddns_program.CloudflareError('HTTP 403'),
    ]
    rec = ddns_program.Reconciler(_config(), cf, clock=clock, backoff_schedule=(30.0, 60.0, 120.0, 300.0))
    table = _table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]})

    # First bootstrap failure -> 30 s backoff.
    rec.initialize(table)
    assert rec.next_deadline() == pytest.approx(clock.now + 30.0)
    clock.advance(29.9)
    calls_before = len(cf.calls)
    rec.step()
    assert len(cf.calls) == calls_before

    # Second bootstrap failure -> 60 s backoff.
    clock.advance(0.1)
    rec.step()
    assert rec.next_deadline() == pytest.approx(clock.now + 60.0)

    # Bootstrap succeeds and creates initial records; backoff resets.
    clock.advance(60.0)
    rec.step()
    assert len(cf.by_slot(FRONT, 'A')) == 1
    assert len(cf.by_slot(FRONT, 'AAAA')) == 1
    assert rec.next_deadline() is None

    # Now fail 5 consecutive writes on A update -> 30, 60, 120, 300, 300 s.
    cf.calls.clear()
    cf.fail_write = [ddns_program.CloudflareError(f'err-{i}') for i in range(5)]
    rec.on_addresses(_table(wan_v4=WAN_V4_NEXT, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))

    observed_delays: list[float] = []
    for _ in range(5):
        due = rec.next_deadline()
        assert due is not None
        delay = due - clock.now
        observed_delays.append(delay)
        clock.advance(delay)
        # Simulate an out-of-band deletion before the final successful retry to prove cache_stale re-lists.
        if len(observed_delays) == 5:
            cf.records.pop(cf.by_slot(FRONT, 'A')[0].record_id)
        rec.step()

    assert observed_delays == [30.0, 60.0, 120.0, 300.0, 300.0]
    assert rec.next_deadline() is None
    assert cf.by_slot(FRONT, 'A')[0].content == WAN_V4_NEXT
    # Because cache_stale triggered a fresh list_records after the out-of-band delete,
    # recovery cleanly used create_record instead of failing forever on a deleted id.
    assert ('list_records', FRONT) in cf.calls
    assert ('create_record', (FRONT, 'A', WAN_V4_NEXT, conventions.ANCHOR_TTL, False)) in cf.calls


def test_uncertain_write_failure_followed_by_revert_relists_and_heals() -> None:
    """After a write failure leaves cache_stale=True, reverting to the prior address still re-lists and heals."""
    clock = FakeClock()
    cf = FakeCloudflare()
    cf.seed(
        ddns_program.DnsRecord('a-1', 'A', FRONT, WAN_V4, conventions.ANCHOR_TTL, False),
        ddns_program.DnsRecord('aaaa-1', 'AAAA', FRONT, _front_v6(PREFIX_A), conventions.ANCHOR_TTL, False),
    )
    rec = ddns_program.Reconciler(_config(), cf, clock=clock, ipv6_debounce=10.0, backoff_schedule=(30.0, 60.0))
    rec.initialize(_table(wan_v4=WAN_V4, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))

    # 1. IPv4: PUT commits WAN_V4_NEXT at Cloudflare, then times out before the response arrives.
    cf.calls.clear()
    cf.fail_after_write = [ddns_program.CloudflareError('read timed out')]
    rec.on_addresses(_table(wan_v4=WAN_V4_NEXT, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert cf.by_slot(FRONT, 'A')[0].content == WAN_V4_NEXT
    retry_at = rec.next_deadline()
    assert retry_at == pytest.approx(clock.now + 30.0)

    # Local WAN reverts to WAN_V4 before retry: stale cache must NOT cancel reconciliation.
    clock.advance(5.0)
    rec.on_addresses(_table(wan_v4=WAN_V4, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert rec.next_deadline() == pytest.approx(retry_at)

    # At retry deadline, reconciler re-lists Cloudflare, discovers WAN_V4_NEXT, and heals back to WAN_V4.
    clock.advance(25.0)
    rec.step()
    assert ('list_records', FRONT) in cf.calls
    assert cf.by_slot(FRONT, 'A')[0].content == WAN_V4
    assert rec.next_deadline() is None

    # 2. IPv6: PUT commits PREFIX_B at Cloudflare, then times out; bridge reverts to PREFIX_A before retry.
    cf.calls.clear()
    cf.fail_after_write = [ddns_program.CloudflareError('read timed out')]
    rec.on_addresses(_table(wan_v4=WAN_V4, bridges={BR_CLUSTER: [_gua(PREFIX_B)]}))
    clock.advance(10.0)
    rec.step()
    assert cf.by_slot(FRONT, 'AAAA')[0].content == _front_v6(PREFIX_B)
    v6_retry_at = rec.next_deadline()
    assert v6_retry_at == pytest.approx(clock.now + 30.0)

    clock.advance(5.0)
    rec.on_addresses(_table(wan_v4=WAN_V4, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert rec.next_deadline() == pytest.approx(v6_retry_at)

    clock.advance(25.0)
    rec.step()
    assert ('list_records', FRONT) in cf.calls
    assert cf.by_slot(FRONT, 'AAAA')[0].content == _front_v6(PREFIX_A)
    assert rec.next_deadline() is None

    # 3. If the failed write never reached Cloudflare and local IPv4 reverts, retry re-lists and makes no writes.
    cf.calls.clear()
    cf.fail_write = [ddns_program.CloudflareError('connection reset')]
    rec.on_addresses(_table(wan_v4=WAN_V4_NEXT, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    clock.advance(5.0)
    rec.on_addresses(_table(wan_v4=WAN_V4, bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    cf.calls.clear()
    clock.advance(25.0)
    rec.step()
    assert cf.calls == [('list_records', FRONT)]
    assert rec.next_deadline() is None


def test_http_client_exceptions_convert_to_sanitized_cloudflare_error_and_backoff() -> None:
    """`http.client.HTTPException` (mid-stream drops, bad status lines, truncated error bodies) enters backoff safely."""
    secret_token = 'cf-secret-http-exc-token-424242'

    def raise_incomplete(_req: urllib.request.Request, _timeout: float) -> tuple[int, bytes]:
        raise http.client.IncompleteRead(f'partial {secret_token}'.encode(), expected=128)

    client_incomplete = ddns_program.CloudflareClient(secret_token, opener=raise_incomplete)
    with pytest.raises(ddns_program.CloudflareError) as exc_info:
        _ = client_incomplete.get_zone_id(ZONE)
    assert 'IncompleteRead' in str(exc_info.value)
    assert secret_token not in str(exc_info.value)

    # Inside Reconciler, IncompleteRead enters capped backoff rather than crashing the daemon.
    clock = FakeClock()
    rec = ddns_program.Reconciler(_config(), client_incomplete, clock=clock, backoff_schedule=(30.0, 60.0))
    rec.initialize(_table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))
    assert rec.next_deadline() == pytest.approx(clock.now + 30.0)

    def raise_bad_status(_req: urllib.request.Request, _timeout: float) -> tuple[int, bytes]:
        raise http.client.BadStatusLine(f'corrupt {secret_token}')

    client_bad_status = ddns_program.CloudflareClient(secret_token, opener=raise_bad_status)
    with pytest.raises(ddns_program.CloudflareError) as bad_info:
        _ = client_bad_status.get_zone_id(ZONE)
    assert secret_token not in str(bad_info.value)
    assert '<redacted>' in str(bad_info.value)

    class _FailingBody(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            _ = size
            raise http.client.IncompleteRead(b'cut', expected=64)

    def raise_http_error_with_truncated_body(req: urllib.request.Request, _timeout: float) -> tuple[int, bytes]:
        raise urllib.error.HTTPError(
            req.full_url,
            502,
            f'Bad Gateway {secret_token}',
            http.client.HTTPMessage(),
            _FailingBody(),
        )

    client_http_err = ddns_program.CloudflareClient(secret_token, opener=raise_http_error_with_truncated_body)
    with pytest.raises(ddns_program.CloudflareError) as http_info:
        _ = client_http_err.get_zone_id(ZONE)
    assert 'HTTP 502' in str(http_info.value)
    assert secret_token not in str(http_info.value)
    assert '<redacted>' in str(http_info.value)


# ---------------------------------------------------------------------------
# 4. Token hygiene against a real local HTTP server
# ---------------------------------------------------------------------------


def test_token_is_never_leaked_in_repr_errors_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    """`CloudflareClient` sends the bearer token and redacts it if an upstream error echoes it back."""
    secret_token = 'cf-secret-token-never-echo-987654'
    seen_auth: list[str | None] = []

    class EchoErrorHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen_auth.append(self.headers.get('Authorization'))
            body = json.dumps(
                {'success': False, 'errors': [{'code': 9109, 'message': f'rejected token {secret_token}'}]}
            ).encode()
            self.send_response(403)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            _ = self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- BaseHTTPRequestHandler signature
            return

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), EchoErrorHandler)
    with local_server.serving(server) as url:
        client = ddns_program.CloudflareClient(secret_token, api_base=url)
        assert secret_token not in repr(client)

        with caplog.at_level(logging.DEBUG, logger='kluster-ddns'):
            with pytest.raises(ddns_program.CloudflareError) as exc_info:
                _ = client.get_zone_id(ZONE)

            rec = ddns_program.Reconciler(_config(), client, clock=FakeClock())
            rec.initialize(_table(bridges={BR_CLUSTER: [_gua(PREFIX_A)]}))

        assert seen_auth == [f'Bearer {secret_token}', f'Bearer {secret_token}']
        assert secret_token not in str(exc_info.value)
        assert '<redacted>' in str(exc_info.value)
        assert secret_token not in caplog.text


# ---------------------------------------------------------------------------
# 5. Pulumi DynamicDns component & target derivation
# ---------------------------------------------------------------------------


def test_uplink_targets_stay_inside_the_gateway_dyndns_zone_and_validate_bridges() -> None:
    """Every derived target comes from `ddns_entries()`, lies in `derived.GATEWAY_DYNDNS_ZONES`, and missing bridges or out-of-zone hosts are refused."""
    with invented_hosts.standing_in():
        targets = ddns.uplink_targets(gateway.NETWORK_BRIDGES)

    assert targets == tuple(
        ddns.UplinkTarget(
            name=host.public_name,
            bridge=gateway.NETWORK_BRIDGES[host.at.network],
            mac=host.at.mac,
        )
        for host in invented_hosts.DDNS_HOSTS
    )
    assert any(target.bridge == gateway.NETWORK_BRIDGES[conventions.CLUSTER_VLAN] for target in targets)
    assert any(target.bridge == gateway.NETWORK_BRIDGES[conventions.SERVER_LAN] for target in targets)
    for target in targets:
        assert any(target.name.endswith(f'.{zone}') for zone in derived.GATEWAY_DYNDNS_ZONES)
        assert target.bridge in gateway.NETWORK_BRIDGES.values()

    # With no DDNS-backed hosts, uplink_targets() is empty.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions.hosts, 'HOSTS', tuple(host for host, _ in invented_hosts.OVERLAY_ONLY_HOSTS))
        assert ddns.uplink_targets(gateway.NETWORK_BRIDGES) == ()

    # Missing bridge for a DDNS host's network is refused.
    without_cluster = {net: br for net, br in gateway.NETWORK_BRIDGES.items() if net != conventions.CLUSTER_VLAN}
    with invented_hosts.standing_in(), pytest.raises(ValueError, match=conventions.CLUSTER_VLAN.name):
        _ = ddns.uplink_targets(without_cluster)

    # Target outside ZONE_SHORT is refused.
    with invented_hosts.standing_in(), pytest.MonkeyPatch.context() as patch:
        patch.setattr(conventions, 'ZONE_SHORT', 'other.invalid')
        with pytest.raises(ValueError, match='outside'):
            _ = ddns.uplink_targets(gateway.NETWORK_BRIDGES)


@pytest_asyncio.fixture
async def monitor() -> Recorder:
    return await run_under_backstop(Recorder(), stack='physical')


@pytest.mark.asyncio
async def test_dynamic_dns_component_delivers_config_secret_token_executable_and_unit(monitor: Recorder) -> None:
    """`DynamicDns` delivers directory, executable, config, root-`0600` secret token, and unit in dependency order."""
    conn = provider.Connection(host='gateway.invalid', port=22, username='root', host_key='ssh-ed25519 AAAA')
    with invented_hosts.standing_in():
        targets = ddns.uplink_targets(gateway.NETWORK_BRIDGES)

    async with declaring():
        mechanism = persistence.DevicePersistence('gw-persistence', connection=conn, packages=('rsync',))
        component = ddns.DynamicDns(
            'gw-ddns',
            connection=conn,
            mechanism=mechanism,
            targets=targets,
            token='a-secret-cf-token',
        )

    assert monitor.inputs_of('gw-ddns-skeleton-ddns', DEVICE_DIRECTORY)['path'] == persistence.skeleton_path(
        ddns.DIRECTORY
    )

    exe = monitor.inputs_of(f'gw-ddns-bin-{ddns.EXECUTABLE}', DEVICE_FILE)
    assert exe['path'] == persistence.executable_path(ddns.EXECUTABLE)
    assert exe['mode'] == persistence.SCRIPT_MODE
    assert exe['hook'] == ddns.restart_hook()
    assert exe['content'] == ddns.executable_script()

    cfg = monitor.inputs_of('gw-ddns-config', DEVICE_FILE)
    assert cfg['path'] == ddns.config_path()
    assert cfg['mode'] == persistence.FILE_MODE
    assert cfg['hook'] == ddns.restart_hook()
    parsed = ddns_program.Config.from_mapping(json.loads(str(cfg['content'])))
    assert parsed.zone == conventions.ZONE_SHORT
    assert [target.name for target in parsed.targets] == [target.name for target in targets]

    tok = monitor.inputs_of('gw-ddns-token', DEVICE_FILE)
    assert tok['path'] == ddns.token_path()
    assert tok['mode'] == ddns.SECRET_MODE
    assert 'content' in monitor.options_of('gw-ddns-token', DEVICE_FILE).additionalSecretOutputs
    assert tok['hook'] == ddns.restart_hook()
    assert await component.token.content.is_secret()

    unit = monitor.inputs_of(f'gw-ddns-unit-{ddns.UNIT}', DEVICE_FILE)
    assert unit['path'] == persistence.unit_source(ddns.UNIT)
    assert ddns.config_path() in str(unit['content'])
    assert ddns.token_path() in str(unit['content'])
    assert persistence.executable_path(ddns.EXECUTABLE) in str(unit['content'])

    unit_deps = set(monitor.depends_on(f'gw-ddns-unit-{ddns.UNIT}'))
    for dep in (component.executable, component.config, component.token):
        assert str(await dep.urn.future()) in unit_deps

    with pytest.raises(ValueError, match='at least one target'):
        _ = ddns.DynamicDns('empty-ddns', connection=conn, mechanism=mechanism, targets=(), token='tok')
