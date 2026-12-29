#!/usr/bin/env python3
"""Gateway dynamic DNS updater: watches kernel addresses over netlink and reconciles Cloudflare A and AAAA records.

**A program of its own.** `physical` delivers this file verbatim to
`/data/custom/bin/kluster-ddns` on the gateway (`components.gateway.ddns`),
where the firmware's Python 3 standard library is the whole environment. So it
imports nothing of `kluster` and nothing third-party: a test holds the imports
to the standard library alone.

**How addresses become records.** The daemon binds a read-only Linux netlink
socket (`AF_NETLINK`, `NETLINK_ROUTE`, `RTMGRP_IPV4_IFADDR | RTMGRP_IPV6_IFADDR`)
and issues an initial `RTM_GETADDR` dump:

-   Each target's `A` record follows the global IPv4 address of the configured
    WAN interface (`eth8`). On a transient WAN flap that leaves the interface
    with no global IPv4 address, existing `A` records stay untouched.
-   Each target's `AAAA` record combines the non-deprecated, non-tentative,
    non-DADFAILED global IPv6 `/64` on the target's bridge (outside `fc00::/7`
    and `fe80::/10`, `RT_SCOPE_UNIVERSE`) with the modified EUI-64 interface
    identifier of the target's MAC.
-   A bridge IPv6 change is debounced (`IPV6_DEBOUNCE_SECONDS`) so router
    advertisements, SLAAC/DAD and downstream consumers settle ahead of DNS
    publication. If a bridge holds no non-deprecated global `/64` continuously
    past `IPV6_ABSENCE_GRACE_SECONDS`, the daemon deletes the target's `AAAA`
    record so clients do not dial a dead IPv6 address during an IPv6-only ISP
    outage.
-   Steady state makes zero Cloudflare API calls. Writes occur only when desired
    state differs from the last confirmed record set: an existing single record
    is updated in place with `PUT` (preserving its Cloudflare record id), a
    missing record is created with `POST`, and duplicates of the same name and
    type are deleted, always with `proxied: false` and the configured TTL.
-   Any Cloudflare or network failure keeps the record dirty and retries with
    capped exponential backoff (`BACKOFF_SCHEDULE`), re-reading the target's
    Cloudflare records before retrying so out-of-band edits or deletions heal
    without a restart.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import http.client
import json
import logging
import os
import selectors
import signal
import socket
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_address
from pathlib import Path
from types import FrameType
from typing import Any, Literal, Protocol, cast, final

__all__ = (
    'BACKOFF_SCHEDULE',
    'CLOUDFLARE_API_BASE',
    'HTTP_TIMEOUT_SECONDS',
    'IFA_ADDRESS',
    'IFA_CACHEINFO',
    'IFA_FLAGS',
    'IFA_F_DADFAILED',
    'IFA_F_DEPRECATED',
    'IFA_F_SECONDARY',
    'IFA_F_TENTATIVE',
    'IFA_LOCAL',
    'IPV6_ABSENCE_GRACE_SECONDS',
    'IPV6_DEBOUNCE_SECONDS',
    'NLMSG_DONE',
    'NLMSG_ERROR',
    'NLMSG_NOOP',
    'NLMSG_OVERRUN',
    'NLM_F_DUMP',
    'NLM_F_REQUEST',
    'RTMGRP_IPV4_IFADDR',
    'RTMGRP_IPV6_IFADDR',
    'RTM_DELADDR',
    'RTM_GETADDR',
    'RTM_NEWADDR',
    'RT_SCOPE_UNIVERSE',
    'AddrEvent',
    'AddrRecord',
    'AddressTable',
    'CloudflareApi',
    'CloudflareClient',
    'CloudflareError',
    'Config',
    'DnsRecord',
    'DumpDone',
    'NetlinkError',
    'NetlinkMessage',
    'NetlinkSocket',
    'NetlinkWatcher',
    'Reconciler',
    'RecordType',
    'Target',
    'build_getaddr_request',
    'eui64_address',
    'eui64_iid',
    'main',
    'parse_netlink_messages',
    'run_loop',
    'select_target_ipv6',
    'select_wan_ipv4',
)

log = logging.getLogger('kluster-ddns')

RecordType = Literal['A', 'AAAA']

#: Default Cloudflare v4 API endpoint.
CLOUDFLARE_API_BASE = 'https://api.cloudflare.com/client/v4'

#: How long a bridge IPv6 change waits before Cloudflare receives the new AAAA.
IPV6_DEBOUNCE_SECONDS = 10.0

#: How long a bridge must lack any non-deprecated global /64 before AAAA is deleted.
IPV6_ABSENCE_GRACE_SECONDS = 60.0

#: Capped exponential backoff sequence (seconds) after a Cloudflare or network error.
BACKOFF_SCHEDULE: tuple[float, ...] = (30.0, 60.0, 120.0, 300.0)

#: Per-request HTTP timeout (seconds) for Cloudflare API calls.
HTTP_TIMEOUT_SECONDS = 15.0

#: Fixed user agent sent to the Cloudflare API.
USER_AGENT = 'kluster-ddns'

#: Linux netlink / rtnetlink constants (`uapi/linux/netlink.h`, `rtnetlink.h`, `if_addr.h`).
NLMSG_NOOP = 1
NLMSG_ERROR = 2
NLMSG_DONE = 3
NLMSG_OVERRUN = 4

NLM_F_REQUEST = 0x0001
NLM_F_ROOT = 0x0100
NLM_F_MATCH = 0x0200
NLM_F_DUMP = NLM_F_ROOT | NLM_F_MATCH

RTM_NEWADDR = 20
RTM_DELADDR = 21
RTM_GETADDR = 22

RTMGRP_IPV4_IFADDR = 0x10
RTMGRP_IPV6_IFADDR = 0x100

RT_SCOPE_UNIVERSE = 0

IFA_ADDRESS = 1
IFA_LOCAL = 2
IFA_CACHEINFO = 6
IFA_FLAGS = 8

IFA_F_SECONDARY = 0x01
IFA_F_DADFAILED = 0x08
IFA_F_DEPRECATED = 0x20
IFA_F_TENTATIVE = 0x40

_NLMSGHDR = struct.Struct('=IHHII')
_NLMSGERR = struct.Struct('=i')
_IFADDRMSG = struct.Struct('=BBBBI')
_RTATTR = struct.Struct('=HH')
_IFA_CACHEINFO = struct.Struct('=IIII')

_NLA_TYPE_MASK = 0x3FFF
_ULA_PREFIX = IPv6Network('fc00::/7')
_LINK_LOCAL_PREFIX = IPv6Network('fe80::/10')
_MAC_OCTETS = 6
_UNIVERSAL_LOCAL_BIT = 0x02
_IPV6_PREFIXLEN_64 = 64
_NETLINK_RCVBUF = 262144
_NETLINK_RECV_SIZE = 65536


def _align4(size: int) -> int:
    return (size + 3) & ~3


def eui64_iid(mac: str) -> int:
    """The 64-bit modified EUI-64 interface identifier of a colon-separated MAC (RFC 4291 Appendix A)."""
    parts = mac.split(':')
    if len(parts) != _MAC_OCTETS or any(len(part) != 2 for part in parts):
        raise ValueError(f'{mac!r} is not a MAC address')
    try:
        octets = bytes(int(part, 16) for part in parts)
    except ValueError as exc:
        raise ValueError(f'{mac!r} is not a MAC address') from exc
    identifier = bytes((octets[0] ^ _UNIVERSAL_LOCAL_BIT, *octets[1:3], 0xFF, 0xFE, *octets[3:]))
    return int.from_bytes(identifier, 'big')


def eui64_address(prefix: IPv6Network, iid: int) -> IPv6Address:
    """Combine a `/64` IPv6 prefix with a 64-bit interface identifier."""
    if prefix.prefixlen != _IPV6_PREFIXLEN_64:
        raise ValueError(f'{prefix} is not a /64')
    return IPv6Address(int(prefix.network_address) | iid)


def _canonical_ip(text: str) -> str:
    """Canonical textual form of an IP address, or `text` unchanged when unparseable."""
    try:
        return str(ip_address(text))
    except ValueError:
        return text


def _as_mapping(value: object) -> Mapping[str, Any] | None:
    return cast('Mapping[str, Any]', value) if isinstance(value, Mapping) else None


def _as_list(value: object) -> list[Any] | None:
    return cast('list[Any]', value) if isinstance(value, list) else None


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@final
@dataclass(frozen=True)
class Target:
    """One public DNS name reconciled by `kluster-ddns`."""

    name: str
    bridge: str
    mac: str
    iid: int = field(init=False)

    def __post_init__(self) -> None:
        if not self.name or self.name.strip() != self.name:
            raise ValueError(f'invalid target name {self.name!r}')
        if not self.bridge or self.bridge.strip() != self.bridge:
            raise ValueError(f'invalid bridge for target {self.name!r}: {self.bridge!r}')
        object.__setattr__(self, 'iid', eui64_iid(self.mac))


@final
@dataclass(frozen=True)
class Config:
    """Declarative runtime configuration loaded from JSON."""

    zone: str
    wan_interface: str
    ttl: int
    targets: tuple[Target, ...]

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> Config:
        """Validate untyped JSON data into a `Config`."""
        zone = raw.get('zone')
        if not isinstance(zone, str) or not zone.strip():
            raise ValueError('config "zone" must be a non-empty string')
        wan_interface = raw.get('wan_interface')
        if not isinstance(wan_interface, str) or not wan_interface.strip():
            raise ValueError('config "wan_interface" must be a non-empty string')
        ttl = raw.get('ttl')
        if not isinstance(ttl, int) or isinstance(ttl, bool) or ttl <= 0:
            raise ValueError(f'config "ttl" must be a positive integer, got {ttl!r}')
        raw_targets = _as_list(raw.get('targets'))
        if raw_targets is None or not raw_targets:
            raise ValueError('config "targets" must be a non-empty list')

        zone_norm = zone.strip().rstrip('.').lower()
        targets: list[Target] = []
        seen: set[str] = set()
        for index, item in enumerate(raw_targets):
            entry = _as_mapping(item)
            if entry is None:
                raise ValueError(f'config targets[{index}] must be an object')
            name = entry.get('name')
            bridge = entry.get('bridge')
            mac = entry.get('mac')
            if not isinstance(name, str) or not isinstance(bridge, str) or not isinstance(mac, str):
                raise ValueError(f'config targets[{index}] requires string fields name, bridge, and mac')
            name_norm = name.strip().rstrip('.').lower()
            if name_norm != zone_norm and not name_norm.endswith(f'.{zone_norm}'):
                raise ValueError(f'target {name!r} is outside zone {zone!r}')
            if name_norm in seen:
                raise ValueError(f'duplicate target {name!r}')
            seen.add(name_norm)
            targets.append(Target(name=name.strip().rstrip('.'), bridge=bridge.strip(), mac=mac.strip()))

        return cls(zone=zone.strip().rstrip('.'), wan_interface=wan_interface.strip(), ttl=ttl, targets=tuple(targets))

    @classmethod
    def load(cls, path: Path) -> Config:
        """Read and validate JSON config from `path`."""
        raw = _as_mapping(json.loads(path.read_text(encoding='utf-8')))
        if raw is None:
            raise ValueError(f'{path} must contain a JSON object')
        return cls.from_mapping(raw)


def load_token(path: Path) -> str:
    """Read the Cloudflare API token from a secret file, refusing an empty value."""
    token = path.read_text(encoding='utf-8').strip()
    if not token:
        raise ValueError(f'token file {path} is empty')
    return token


# ---------------------------------------------------------------------------
# Linux Netlink (`NETLINK_ROUTE` address state)
# ---------------------------------------------------------------------------


@final
@dataclass(frozen=True)
class AddrRecord:
    """One IPv4 or IPv6 address held on a kernel interface."""

    interface: str
    family: int
    address: IPv4Address | IPv6Address
    prefixlen: int
    scope: int
    flags: int
    preferred_lft: int | None = None
    cstamp: int = 0


@final
@dataclass(frozen=True)
class AddrEvent:
    """Parsed `RTM_NEWADDR` or `RTM_DELADDR` netlink message."""

    kind: Literal['new', 'del']
    seq: int
    ifindex: int
    family: int
    address: IPv4Address | IPv6Address
    prefixlen: int
    scope: int
    flags: int
    preferred_lft: int | None = None
    cstamp: int = 0


@final
@dataclass(frozen=True)
class DumpDone:
    """Parsed `NLMSG_DONE` message terminating a multipart dump."""

    seq: int


@final
@dataclass(frozen=True)
class NetlinkError:
    """Parsed `NLMSG_ERROR` message (negative errno, or 0 for ACK)."""

    seq: int
    code: int


NetlinkMessage = AddrEvent | DumpDone | NetlinkError


def build_getaddr_request(seq: int) -> bytes:
    """Build an `RTM_GETADDR` multipart dump request across IPv4 and IPv6."""
    length = _NLMSGHDR.size + _IFADDRMSG.size
    header = _NLMSGHDR.pack(length, RTM_GETADDR, NLM_F_REQUEST | NLM_F_DUMP, seq, 0)
    body = _IFADDRMSG.pack(socket.AF_UNSPEC, 0, 0, 0, 0)
    return header + body


def parse_netlink_messages(data: bytes) -> list[NetlinkMessage]:
    """Decode one or more netlink messages from a `NETLINK_ROUTE` datagram."""
    messages: list[NetlinkMessage] = []
    offset = 0
    total = len(data)
    while offset + _NLMSGHDR.size <= total:
        nlmsg_len, nlmsg_type, _nlmsg_flags, nlmsg_seq, _nlmsg_pid = _NLMSGHDR.unpack_from(data, offset)
        if nlmsg_len < _NLMSGHDR.size or offset + nlmsg_len > total:
            break
        payload_start = offset + _NLMSGHDR.size
        payload_end = offset + nlmsg_len
        offset += _align4(nlmsg_len)

        if nlmsg_type == NLMSG_NOOP:
            continue
        if nlmsg_type == NLMSG_DONE:
            messages.append(DumpDone(seq=nlmsg_seq))
            continue
        if nlmsg_type == NLMSG_ERROR:
            if payload_start + _NLMSGERR.size <= payload_end:
                (code,) = _NLMSGERR.unpack_from(data, payload_start)
                messages.append(NetlinkError(seq=nlmsg_seq, code=code))
            continue
        if nlmsg_type not in (RTM_NEWADDR, RTM_DELADDR):
            continue
        if payload_start + _IFADDRMSG.size > payload_end:
            continue

        family, prefixlen, ifa_flags, scope, ifindex = _IFADDRMSG.unpack_from(data, payload_start)
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue

        addr_bytes: bytes | None = None
        local_bytes: bytes | None = None
        ext_flags: int | None = None
        preferred_lft: int | None = None
        cstamp = 0

        attr_off = payload_start + _align4(_IFADDRMSG.size)
        while attr_off + _RTATTR.size <= payload_end:
            rta_len, rta_type = _RTATTR.unpack_from(data, attr_off)
            if rta_len < _RTATTR.size or attr_off + rta_len > payload_end:
                break
            val_start = attr_off + _RTATTR.size
            val_end = attr_off + rta_len
            attr_kind = rta_type & _NLA_TYPE_MASK
            if attr_kind == IFA_ADDRESS:
                addr_bytes = data[val_start:val_end]
            elif attr_kind == IFA_LOCAL:
                local_bytes = data[val_start:val_end]
            elif attr_kind == IFA_FLAGS and val_end - val_start >= 4:
                (ext_flags,) = struct.unpack_from('=I', data, val_start)
            elif attr_kind == IFA_CACHEINFO and val_end - val_start >= _IFA_CACHEINFO.size:
                preferred_lft, _valid, cstamp, _tstamp = _IFA_CACHEINFO.unpack_from(data, val_start)
            attr_off += _align4(rta_len)

        raw_ip = local_bytes if local_bytes is not None else addr_bytes
        expected_len = 4 if family == socket.AF_INET else 16
        if raw_ip is None or len(raw_ip) != expected_len:
            continue

        parsed_ip: IPv4Address | IPv6Address = IPv4Address(raw_ip) if family == socket.AF_INET else IPv6Address(raw_ip)
        flags = ext_flags if ext_flags is not None else ifa_flags
        kind: Literal['new', 'del'] = 'new' if nlmsg_type == RTM_NEWADDR else 'del'
        messages.append(
            AddrEvent(
                kind=kind,
                seq=nlmsg_seq,
                ifindex=ifindex,
                family=family,
                address=parsed_ip,
                prefixlen=prefixlen,
                scope=scope,
                flags=flags,
                preferred_lft=preferred_lft,
                cstamp=cstamp,
            )
        )
    return messages


class AddressTable:
    """In-memory snapshot of kernel interface addresses kept current from netlink events."""

    def __init__(self, records: Iterable[AddrRecord] = ()) -> None:
        self._by_key: dict[tuple[str, IPv4Address | IPv6Address], AddrRecord] = {}
        for record in records:
            self._by_key[(record.interface, record.address)] = record

    def apply(self, event: AddrEvent, interface: str) -> None:
        """Apply one `RTM_NEWADDR` or `RTM_DELADDR` event for `interface`."""
        key = (interface, event.address)
        if event.kind == 'del':
            self._by_key.pop(key, None)
            return
        self._by_key[key] = AddrRecord(
            interface=interface,
            family=event.family,
            address=event.address,
            prefixlen=event.prefixlen,
            scope=event.scope,
            flags=event.flags,
            preferred_lft=event.preferred_lft,
            cstamp=event.cstamp,
        )

    def clear(self) -> None:
        self._by_key.clear()

    def for_interface(self, interface: str, *, family: int) -> list[AddrRecord]:
        return [record for record in self._by_key.values() if record.interface == interface and record.family == family]


def select_wan_ipv4(table: AddressTable, wan_interface: str) -> str | None:
    """Select the global IPv4 address of `wan_interface`, or `None` if absent."""
    candidates: list[tuple[int, str]] = []
    for record in table.for_interface(wan_interface, family=socket.AF_INET):
        if record.scope != RT_SCOPE_UNIVERSE:
            continue
        addr = record.address
        if not isinstance(addr, IPv4Address):
            continue
        if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
            continue
        secondary = 1 if (record.flags & IFA_F_SECONDARY) else 0
        candidates.append((secondary, str(addr)))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][1]


def select_target_ipv6(table: AddressTable, target: Target) -> str | None:
    """Derive `target`'s EUI-64 GUA from its bridge's non-deprecated global `/64`, or `None` if absent."""
    candidates: list[tuple[int, int, str, IPv6Network]] = []
    for record in table.for_interface(target.bridge, family=socket.AF_INET6):
        if record.scope != RT_SCOPE_UNIVERSE or record.prefixlen != _IPV6_PREFIXLEN_64:
            continue
        if record.flags & (IFA_F_DEPRECATED | IFA_F_TENTATIVE | IFA_F_DADFAILED):
            continue
        if record.preferred_lft is not None and record.preferred_lft == 0:
            continue
        addr = record.address
        if not isinstance(addr, IPv6Address):
            continue
        if addr in _ULA_PREFIX or addr in _LINK_LOCAL_PREFIX:
            continue
        if addr.is_loopback or addr.is_unspecified or addr.is_multicast:
            continue
        prefix = IPv6Network((addr, _IPV6_PREFIXLEN_64), strict=False)
        pref_rank = -(record.preferred_lft if record.preferred_lft is not None else 0)
        candidates.append((pref_rank, -record.cstamp, str(prefix), prefix))
    if not candidates:
        return None
    candidates.sort()
    return str(eui64_address(candidates[0][3], target.iid))


class NetlinkSocket(Protocol):
    """Minimal socket interface used by `NetlinkWatcher`."""

    def fileno(self) -> int: ...
    def recv(self, bufsize: int, /) -> bytes: ...
    def sendall(self, data: bytes, /) -> None: ...
    def close(self) -> None: ...


class NetlinkWatcher:
    """Read-only `AF_NETLINK` (`NETLINK_ROUTE`) socket tracking interface address changes."""

    def __init__(
        self,
        *,
        ifindex_resolver: Callable[[int], str | None] | None = None,
        initial_interfaces: Callable[[], Iterable[tuple[int, str]]] | None = None,
        sock: NetlinkSocket | None = None,
    ) -> None:
        if sock is None:
            raw_sock = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE)
            with contextlib.suppress(OSError):
                raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _NETLINK_RCVBUF)
            raw_sock.bind((0, RTMGRP_IPV4_IFADDR | RTMGRP_IPV6_IFADDR))
            raw_sock.setblocking(False)
            self._sock: NetlinkSocket = raw_sock
        else:
            self._sock = sock
        self._seq = 0
        self._resolver = ifindex_resolver or self._default_resolve
        self._ifnames: dict[int, str] = {}
        loader = initial_interfaces or socket.if_nameindex
        for index, name in loader():
            self._ifnames[index] = name
        self.table = AddressTable()

    @staticmethod
    def _default_resolve(ifindex: int) -> str | None:
        try:
            return socket.if_indextoname(ifindex)
        except OSError:
            return None

    def fileno(self) -> int:
        return self._sock.fileno()

    def close(self) -> None:
        self._sock.close()

    def _interface_name(self, ifindex: int) -> str | None:
        cached = self._ifnames.get(ifindex)
        resolved = self._resolver(ifindex)
        if resolved is not None:
            self._ifnames[ifindex] = resolved
            return resolved
        return cached

    def _discard_buffered(self, deadline: float) -> None:
        """Drain already-buffered packets so pre-dump notifications cannot replay onto a fresh snapshot."""
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError('timed out draining netlink socket before RTM_GETADDR dump')
            try:
                _ = self._sock.recv(_NETLINK_RECV_SIZE)
            except BlockingIOError:
                return
            except OSError as exc:
                if exc.errno == errno.ENOBUFS:
                    continue
                raise

    def dump(self, *, timeout: float = 5.0) -> AddressTable:
        """Issue an `RTM_GETADDR` dump and replace `self.table` with the complete kernel snapshot."""
        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as selector:
            selector.register(self._sock, selectors.EVENT_READ)
            while True:
                self._discard_buffered(deadline)
                self._seq += 1
                dump_seq = self._seq
                self._sock.sendall(build_getaddr_request(dump_seq))

                fresh = AddressTable()
                queued: list[AddrEvent] = []
                restart = False
                while not restart:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('timed out waiting for netlink RTM_GETADDR dump')
                    ready = selector.select(timeout=remaining)
                    if not ready:
                        raise TimeoutError('timed out waiting for netlink RTM_GETADDR dump')
                    while True:
                        try:
                            packet = self._sock.recv(_NETLINK_RECV_SIZE)
                        except BlockingIOError:
                            break
                        except OSError as exc:
                            if exc.errno == errno.ENOBUFS:
                                log.warning('netlink buffer overflow (ENOBUFS) during dump; restarting dump')
                                restart = True
                                break
                            raise
                        for message in parse_netlink_messages(packet):
                            if isinstance(message, DumpDone) and message.seq == dump_seq:
                                for pending in queued:
                                    iface = self._interface_name(pending.ifindex)
                                    if iface is not None:
                                        fresh.apply(pending, iface)
                                self.table = fresh
                                return self.table
                            if isinstance(message, NetlinkError) and message.seq == dump_seq and message.code != 0:
                                raise OSError(-message.code, os.strerror(-message.code))
                            if isinstance(message, AddrEvent):
                                if message.seq == dump_seq:
                                    iface = self._interface_name(message.ifindex)
                                    if iface is not None:
                                        fresh.apply(message, iface)
                                elif message.seq == 0:
                                    queued.append(message)

    def drain_events(self) -> bool:
        """Read all queued netlink notifications into `self.table`. Returns `True` if any event was processed."""
        changed = False
        while True:
            try:
                packet = self._sock.recv(_NETLINK_RECV_SIZE)
            except BlockingIOError:
                return changed
            except OSError as exc:
                if exc.errno == errno.ENOBUFS:
                    log.warning('netlink buffer overflow (ENOBUFS); re-dumping kernel address table')
                    self.dump()
                    return True
                raise
            for message in parse_netlink_messages(packet):
                if isinstance(message, AddrEvent):
                    iface = self._interface_name(message.ifindex)
                    if iface is not None:
                        self.table.apply(message, iface)
                        changed = True


# ---------------------------------------------------------------------------
# Cloudflare API v4 client (stdlib `urllib.request`)
# ---------------------------------------------------------------------------


@final
@dataclass(frozen=True)
class DnsRecord:
    """One Cloudflare DNS record as returned by the v4 API."""

    record_id: str
    record_type: RecordType
    name: str
    content: str
    ttl: int
    proxied: bool


class CloudflareError(RuntimeError):
    """Raised on any Cloudflare HTTP, API-envelope, or transport failure; caught by `Reconciler` to trigger backoff."""


class CloudflareApi(Protocol):
    """Minimal Cloudflare DNS API surface consumed by `Reconciler`."""

    def get_zone_id(self, zone: str) -> str: ...
    def list_records(self, zone_id: str, name: str) -> list[DnsRecord]: ...
    def create_record(
        self, zone_id: str, *, record_type: RecordType, name: str, content: str, ttl: int, proxied: bool
    ) -> DnsRecord: ...
    def update_record(
        self,
        zone_id: str,
        record_id: str,
        *,
        record_type: RecordType,
        name: str,
        content: str,
        ttl: int,
        proxied: bool,
    ) -> DnsRecord: ...
    def delete_record(self, zone_id: str, record_id: str) -> None: ...


def _sanitize(text: str, token: str) -> str:
    """Ensure the bearer token never appears in an error or log line."""
    return text.replace(token, '<redacted>') if token else text


def _error_summary(payload: object, token: str) -> str:
    body = _as_mapping(payload)
    if body is None:
        return 'malformed error payload'
    errors = _as_list(body.get('errors'))
    if not errors:
        return 'no error detail'
    parts: list[str] = []
    for entry in errors[:3]:
        item = _as_mapping(entry)
        if item is not None:
            code = item.get('code')
            msg = item.get('message')
            parts.append(f'{code}: {msg}' if code is not None else str(msg))
        else:
            parts.append(str(entry))
    return _sanitize('; '.join(parts), token)


def _parse_dns_record(raw: Mapping[str, Any]) -> DnsRecord | None:
    rtype = raw.get('type')
    if rtype not in ('A', 'AAAA'):
        return None
    record_id = raw.get('id')
    name = raw.get('name')
    content = raw.get('content')
    ttl = raw.get('ttl')
    proxied = raw.get('proxied')
    if (
        not isinstance(record_id, str)
        or not isinstance(name, str)
        or not isinstance(content, str)
        or not isinstance(ttl, int)
        or isinstance(ttl, bool)
        or not isinstance(proxied, bool)
    ):
        raise CloudflareError('Cloudflare DNS record response is missing required fields')
    return DnsRecord(
        record_id=record_id,
        record_type=rtype,
        name=name.rstrip('.').lower(),
        content=content,
        ttl=ttl,
        proxied=proxied,
    )


class CloudflareClient:
    """Stdlib HTTP client for Cloudflare API v4 DNS records. Never logs or exposes its token."""

    def __init__(
        self,
        token: str,
        *,
        api_base: str = CLOUDFLARE_API_BASE,
        timeout: float = HTTP_TIMEOUT_SECONDS,
        opener: Callable[[urllib.request.Request, float], tuple[int, bytes]] | None = None,
    ) -> None:
        if not token:
            raise ValueError('Cloudflare API token must be non-empty')
        self._token = token
        self._api_base = api_base.rstrip('/')
        self._timeout = timeout
        self._opener = opener or self._default_open

    def __repr__(self) -> str:
        return f'CloudflareClient(api_base={self._api_base!r})'

    @staticmethod
    def _default_open(request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()

    def _request(self, method: str, path: str, *, query: Mapping[str, str] | None = None, body: object = None) -> Any:
        url = f'{self._api_base}{path}'
        if query:
            url = f'{url}?{urllib.parse.urlencode(query)}'
        payload = None if body is None else json.dumps(body).encode('utf-8')
        headers = {
            'Authorization': f'Bearer {self._token}',
            'Accept': 'application/json',
            'User-Agent': USER_AGENT,
        }
        if payload is not None:
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(url, data=payload, headers=headers, method=method)

        try:
            status, raw = self._opener(request, self._timeout)
        except urllib.error.HTTPError as exc:
            err_body = b''
            with contextlib.suppress(OSError, http.client.HTTPException):
                err_body = exc.read()
            detail = self._format_http_error(err_body, exc.reason)
            raise CloudflareError(f'Cloudflare {method} {path} returned HTTP {exc.code}: {detail}') from None
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            reason = _sanitize(str(exc), self._token)
            raise CloudflareError(f'Cloudflare {method} {path} transport error: {reason}') from None

        try:
            raw_parsed: Any = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise CloudflareError(f'Cloudflare {method} {path} returned non-JSON body (HTTP {status})') from None

        parsed = _as_mapping(raw_parsed)
        if parsed is None:
            raise CloudflareError(f'Cloudflare {method} {path} returned unexpected JSON shape (HTTP {status})')
        if status >= 400 or parsed.get('success') is not True:
            detail = _error_summary(parsed, self._token)
            raise CloudflareError(f'Cloudflare {method} {path} failed (HTTP {status}): {detail}')
        return parsed.get('result')

    def _format_http_error(self, body: bytes, reason: object) -> str:
        try:
            parsed: Any = json.loads(body.decode('utf-8'))
            return _error_summary(parsed, self._token)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _sanitize(str(reason), self._token)

    def get_zone_id(self, zone: str) -> str:
        result = _as_list(self._request('GET', '/zones', query={'name': zone}))
        if result is None:
            raise CloudflareError(f'Cloudflare zone lookup for {zone!r} returned unexpected result')
        want = zone.rstrip('.').lower()
        for entry in result:
            item = _as_mapping(entry)
            if item is None:
                continue
            entry_name = item.get('name')
            entry_id = item.get('id')
            if isinstance(entry_name, str) and entry_name.rstrip('.').lower() == want and isinstance(entry_id, str):
                return entry_id
        raise CloudflareError(f'Cloudflare zone {zone!r} not found')

    def list_records(self, zone_id: str, name: str) -> list[DnsRecord]:
        result = _as_list(
            self._request('GET', f'/zones/{zone_id}/dns_records', query={'name': name, 'per_page': '100'})
        )
        if result is None:
            raise CloudflareError(f'Cloudflare record listing for {name!r} returned unexpected result')
        want = name.rstrip('.').lower()
        records: list[DnsRecord] = []
        for entry in result:
            item = _as_mapping(entry)
            if item is None:
                continue
            parsed = _parse_dns_record(item)
            if parsed is not None and parsed.name == want:
                records.append(parsed)
        return records

    def create_record(
        self, zone_id: str, *, record_type: RecordType, name: str, content: str, ttl: int, proxied: bool
    ) -> DnsRecord:
        result = _as_mapping(
            self._request(
                'POST',
                f'/zones/{zone_id}/dns_records',
                body={'type': record_type, 'name': name, 'content': content, 'ttl': ttl, 'proxied': proxied},
            )
        )
        if result is None:
            raise CloudflareError(f'Cloudflare create for {name} {record_type} returned unexpected result')
        parsed = _parse_dns_record(result)
        if parsed is None:
            raise CloudflareError(f'Cloudflare create for {name} {record_type} returned unexpected type')
        return parsed

    def update_record(
        self,
        zone_id: str,
        record_id: str,
        *,
        record_type: RecordType,
        name: str,
        content: str,
        ttl: int,
        proxied: bool,
    ) -> DnsRecord:
        result = _as_mapping(
            self._request(
                'PUT',
                f'/zones/{zone_id}/dns_records/{record_id}',
                body={'type': record_type, 'name': name, 'content': content, 'ttl': ttl, 'proxied': proxied},
            )
        )
        if result is None:
            raise CloudflareError(f'Cloudflare update for {name} {record_type} returned unexpected result')
        parsed = _parse_dns_record(result)
        if parsed is None:
            raise CloudflareError(f'Cloudflare update for {name} {record_type} returned unexpected type')
        return parsed

    def delete_record(self, zone_id: str, record_id: str) -> None:
        _ = self._request('DELETE', f'/zones/{zone_id}/dns_records/{record_id}')


# ---------------------------------------------------------------------------
# Deterministic reconciliation state machine
# ---------------------------------------------------------------------------


@dataclass
class _RecordSlot:
    """Tracked reconciliation state for one `(target.name, record_type)` pair."""

    target: Target
    record_type: RecordType
    #: Desired IP address string, or `None` when absent on the local interface.
    desired: str | None = None
    #: Last confirmed Cloudflare records for this `(name, type)`. `None` until initial sync succeeds.
    confirmed: list[DnsRecord] | None = None
    #: Whether `confirmed` must be re-fetched from Cloudflare before writing (after a failed write).
    cache_stale: bool = False
    #: Earliest monotonic timestamp at which a pending change may be pushed (debounce / absence grace).
    debounce_until: float | None = None
    #: When `AAAA` first observed absence of any non-deprecated global `/64`.
    absence_since: float | None = None
    #: Consecutive Cloudflare failures for this slot and next retry deadline.
    failures: int = 0
    retry_at: float | None = None
    #: Whether startup has observed an address state for this slot.
    initialized: bool = False

    def matches_confirmed(self, ttl: int) -> bool:
        """Return `True` when `confirmed` is fresh and already equals `desired` with `proxied=False` and `ttl`."""
        if self.confirmed is None or self.cache_stale:
            return False
        if self.desired is None:
            # IPv4 WAN flaps leave A untouched; AAAA wants zero records once grace expires.
            if self.record_type == 'A':
                return True
            return len(self.confirmed) == 0
        if len(self.confirmed) != 1:
            return False
        rec = self.confirmed[0]
        return _canonical_ip(rec.content) == _canonical_ip(self.desired) and rec.ttl == ttl and rec.proxied is False

    def needs_action(self, ttl: int) -> bool:
        if self.confirmed is None:
            return True
        if self.record_type == 'A' and self.desired is None:
            return False
        return not self.matches_confirmed(ttl)

    def ready_at(self, ttl: int) -> float | None:
        if not self.needs_action(ttl):
            return None
        deadlines = [t for t in (self.debounce_until, self.retry_at) if t is not None]
        return max(deadlines) if deadlines else 0.0


class Reconciler:
    """Event-driven reconciler driving `CloudflareApi` from `AddressTable` snapshots.

    All time comes from `clock`, so unit tests advance debounce, absence grace,
    and exponential backoff deterministically with zero wall-clock sleeps.
    """

    def __init__(
        self,
        config: Config,
        client: CloudflareApi,
        *,
        clock: Callable[[], float] = time.monotonic,
        ipv6_debounce: float = IPV6_DEBOUNCE_SECONDS,
        ipv6_absence_grace: float = IPV6_ABSENCE_GRACE_SECONDS,
        backoff_schedule: Sequence[float] = BACKOFF_SCHEDULE,
    ) -> None:
        if not backoff_schedule or any(delay <= 0 for delay in backoff_schedule):
            raise ValueError('backoff_schedule must be non-empty positive numbers')
        self.config = config
        self.client = client
        self.clock = clock
        self.ipv6_debounce = ipv6_debounce
        self.ipv6_absence_grace = ipv6_absence_grace
        self.backoff_schedule = tuple(backoff_schedule)

        self._zone_id: str | None = None
        self._bootstrap_failures = 0
        self._bootstrap_retry_at: float | None = None
        self._slots: dict[tuple[str, RecordType], _RecordSlot] = {}
        for target in config.targets:
            self._slots[(target.name, 'A')] = _RecordSlot(target=target, record_type='A')
            self._slots[(target.name, 'AAAA')] = _RecordSlot(target=target, record_type='AAAA')

    def _backoff_delay(self, failures: int) -> float:
        index = min(max(failures - 1, 0), len(self.backoff_schedule) - 1)
        return self.backoff_schedule[index]

    def initialize(self, table: AddressTable) -> None:
        """Apply the initial `RTM_GETADDR` snapshot and run the first reconcile pass."""
        now = self.clock()
        self._observe(table, now, startup=True)
        self.step()

    def on_addresses(self, table: AddressTable) -> None:
        """Update desired addresses and timers after a netlink change, then run due work."""
        now = self.clock()
        self._observe(table, now, startup=False)
        self.step()

    def _observe(self, table: AddressTable, now: float, *, startup: bool) -> None:
        wan_v4 = select_wan_ipv4(table, self.config.wan_interface)
        for target in self.config.targets:
            self._observe_v4(self._slots[(target.name, 'A')], wan_v4, now)
            target_v6 = select_target_ipv6(table, target)
            self._observe_v6(self._slots[(target.name, 'AAAA')], target_v6, now, startup=startup)

    def _observe_v4(self, slot: _RecordSlot, address: str | None, now: float) -> None:
        slot.initialized = True
        if address is None:
            # Leave A untouched on transient WAN flaps.
            slot.desired = None
            slot.debounce_until = None
            slot.retry_at = None
            slot.failures = 0
            return
        if address != slot.desired:
            slot.desired = address
            if slot.matches_confirmed(self.config.ttl):
                slot.debounce_until = None
                slot.retry_at = None
                slot.failures = 0
            else:
                slot.debounce_until = now

    def _observe_v6(self, slot: _RecordSlot, address: str | None, now: float, *, startup: bool) -> None:
        was_initialized = slot.initialized
        slot.initialized = True
        if address is not None:
            slot.absence_since = None
            if address != slot.desired or not was_initialized:
                slot.desired = address
                if slot.matches_confirmed(self.config.ttl):
                    slot.debounce_until = None
                    slot.retry_at = None
                    slot.failures = 0
                elif startup:
                    slot.debounce_until = now
                else:
                    slot.debounce_until = now + self.ipv6_debounce
                    log.info(
                        '%s AAAA changed to %s; debouncing %.1fs',
                        slot.target.name,
                        address,
                        self.ipv6_debounce,
                    )
            return

        # Bridge holds no non-deprecated global /64.
        if slot.desired is not None or slot.absence_since is None:
            slot.desired = None
            if slot.matches_confirmed(self.config.ttl):
                slot.absence_since = None
                slot.debounce_until = None
                slot.retry_at = None
                slot.failures = 0
            else:
                slot.absence_since = now
                slot.debounce_until = now + self.ipv6_absence_grace
                log.info(
                    '%s bridge %s has no non-deprecated global /64; waiting %.1fs before deleting AAAA',
                    slot.target.name,
                    slot.target.bridge,
                    self.ipv6_absence_grace,
                )

    def next_deadline(self) -> float | None:
        """Return the earliest monotonic timestamp at which work is due, or `None` in steady state."""
        deadlines: list[float] = []
        if self._bootstrap_retry_at is not None:
            deadlines.append(self._bootstrap_retry_at)
        elif self._zone_id is None or any(slot.confirmed is None for slot in self._slots.values()):
            deadlines.append(0.0)
        else:
            for slot in self._slots.values():
                due = slot.ready_at(self.config.ttl)
                if due is not None:
                    deadlines.append(due)
        return min(deadlines) if deadlines else None

    def step(self) -> None:
        """Execute bootstrap and any due record reconciliations at `self.clock()`."""
        now = self.clock()
        if not self._ensure_bootstrapped(now):
            return
        assert self._zone_id is not None

        for slot in self._slots.values():
            due = slot.ready_at(self.config.ttl)
            if due is None or now < due:
                continue
            self._reconcile_slot(self._zone_id, slot, now)

    def _ensure_bootstrapped(self, now: float) -> bool:
        if self._zone_id is not None and all(slot.confirmed is not None for slot in self._slots.values()):
            return True
        if self._bootstrap_retry_at is not None and now < self._bootstrap_retry_at:
            return False

        try:
            if self._zone_id is None:
                self._zone_id = self.client.get_zone_id(self.config.zone)
                log.info('resolved Cloudflare zone %s', self.config.zone)
            for target in self.config.targets:
                a_slot = self._slots[(target.name, 'A')]
                aaaa_slot = self._slots[(target.name, 'AAAA')]
                if a_slot.confirmed is not None and aaaa_slot.confirmed is not None:
                    continue
                existing = self.client.list_records(self._zone_id, target.name)
                self._store_listed(target.name, existing)
        except CloudflareError as exc:
            self._bootstrap_failures += 1
            delay = self._backoff_delay(self._bootstrap_failures)
            self._bootstrap_retry_at = now + delay
            log.error('Cloudflare bootstrap failed (%s); retrying in %.0fs', exc, delay)
            return False

        if self._bootstrap_failures > 0:
            log.info('Cloudflare bootstrap recovered after %d failure(s)', self._bootstrap_failures)
        self._bootstrap_failures = 0
        self._bootstrap_retry_at = None
        return True

    def _store_listed(self, name: str, records: Sequence[DnsRecord]) -> None:
        by_type: dict[RecordType, list[DnsRecord]] = {'A': [], 'AAAA': []}
        for rec in records:
            by_type[rec.record_type].append(rec)
        for rtype in ('A', 'AAAA'):
            slot = self._slots[(name, rtype)]
            slot.confirmed = by_type[rtype]
            slot.cache_stale = False
            if slot.matches_confirmed(self.config.ttl):
                slot.absence_since = None
                slot.debounce_until = None
                slot.retry_at = None
                slot.failures = 0

    def _reconcile_slot(self, zone_id: str, slot: _RecordSlot, now: float) -> None:
        try:
            if slot.cache_stale:
                existing = self.client.list_records(zone_id, slot.target.name)
                slot.confirmed = [rec for rec in existing if rec.record_type == slot.record_type]
                slot.cache_stale = False

            assert slot.confirmed is not None
            if slot.matches_confirmed(self.config.ttl):
                slot.absence_since = None
                slot.debounce_until = None
                slot.retry_at = None
                slot.failures = 0
                return

            if slot.desired is None:
                # Only AAAA deletes on sustained absence; A leaves records untouched.
                if slot.record_type == 'AAAA':
                    for rec in slot.confirmed:
                        self.client.delete_record(zone_id, rec.record_id)
                        log.info('deleted %s AAAA (%s)', slot.target.name, rec.content)
                    slot.confirmed = []
            elif not slot.confirmed:
                created = self.client.create_record(
                    zone_id,
                    record_type=slot.record_type,
                    name=slot.target.name,
                    content=slot.desired,
                    ttl=self.config.ttl,
                    proxied=False,
                )
                slot.confirmed = [created]
                log.info('created %s %s -> %s', slot.target.name, slot.record_type, slot.desired)
            else:
                # Prefer keeping a record whose content already matches, else the first record,
                # updating in place with PUT to preserve the Cloudflare record id.
                desired_canon = _canonical_ip(slot.desired)
                primary = next(
                    (rec for rec in slot.confirmed if _canonical_ip(rec.content) == desired_canon),
                    slot.confirmed[0],
                )
                duplicates = [rec for rec in slot.confirmed if rec.record_id != primary.record_id]
                if (
                    _canonical_ip(primary.content) != desired_canon
                    or primary.ttl != self.config.ttl
                    or primary.proxied is not False
                ):
                    primary = self.client.update_record(
                        zone_id,
                        primary.record_id,
                        record_type=slot.record_type,
                        name=slot.target.name,
                        content=slot.desired,
                        ttl=self.config.ttl,
                        proxied=False,
                    )
                    log.info('updated %s %s -> %s', slot.target.name, slot.record_type, slot.desired)
                for dup in duplicates:
                    self.client.delete_record(zone_id, dup.record_id)
                    log.info('deleted duplicate %s %s (%s)', slot.target.name, slot.record_type, dup.content)
                slot.confirmed = [primary]
        except CloudflareError as exc:
            slot.failures += 1
            slot.cache_stale = True
            delay = self._backoff_delay(slot.failures)
            slot.retry_at = now + delay
            log.error(
                'reconcile %s %s failed (%s); retrying in %.0fs',
                slot.target.name,
                slot.record_type,
                exc,
                delay,
            )
            return

        if slot.failures > 0:
            log.info(
                'reconcile %s %s recovered after %d failure(s)',
                slot.target.name,
                slot.record_type,
                slot.failures,
            )
        if slot.desired is None:
            slot.absence_since = None
        slot.failures = 0
        slot.retry_at = None
        slot.debounce_until = None


# ---------------------------------------------------------------------------
# Process event loop and CLI
# ---------------------------------------------------------------------------


def run_loop(
    watcher: NetlinkWatcher,
    reconciler: Reconciler,
    *,
    clock: Callable[[], float] = time.monotonic,
    install_signals: bool = True,
) -> None:
    """Drive `reconciler` from `watcher` until `SIGTERM` or `SIGINT`."""
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_r, False)
    os.set_blocking(wake_w, False)
    stop_signal: int | None = None

    def handle_stop(signum: int, _frame: FrameType | None) -> None:
        nonlocal stop_signal
        stop_signal = signum
        with contextlib.suppress(OSError):
            os.write(wake_w, b'x')

    previous: dict[int, Any] = {}
    if install_signals:
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.signal(sig, handle_stop)

    try:
        table = watcher.dump()
        reconciler.initialize(table)

        with selectors.DefaultSelector() as selector:
            selector.register(watcher, selectors.EVENT_READ, data='netlink')
            selector.register(wake_r, selectors.EVENT_READ, data='wake')

            while stop_signal is None:
                deadline = reconciler.next_deadline()
                timeout = None if deadline is None else max(0.0, deadline - clock())
                try:
                    events = selector.select(timeout=timeout)
                except InterruptedError:
                    continue

                netlink_ready = False
                for key, _mask in events:
                    if key.data == 'wake':
                        with contextlib.suppress(BlockingIOError):
                            _ = os.read(wake_r, 64)
                    elif key.data == 'netlink':
                        netlink_ready = True

                if stop_signal is not None:
                    break
                if netlink_ready and watcher.drain_events():
                    reconciler.on_addresses(watcher.table)
                else:
                    reconciler.step()

        if stop_signal is not None:
            log.info('received signal %d; shutting down', stop_signal)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        os.close(wake_r)
        os.close(wake_w)


def _parse_backoff(text: str) -> tuple[float, ...]:
    values = tuple(float(part.strip()) for part in text.split(',') if part.strip())
    if not values or any(v <= 0 for v in values):
        raise argparse.ArgumentTypeError('backoff must be a comma-separated list of positive numbers')
    return values


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='kluster-ddns', description='Gateway dynamic DNS updater for Cloudflare.')
    parser.add_argument('--config', type=Path, required=True, help='Path to declarative JSON config file.')
    parser.add_argument('--token-file', type=Path, required=True, help='Path to root-0600 Cloudflare API token file.')
    parser.add_argument('--api-base', default=CLOUDFLARE_API_BASE, help='Cloudflare v4 API base URL.')
    parser.add_argument(
        '--ipv6-debounce',
        type=float,
        default=IPV6_DEBOUNCE_SECONDS,
        help='Seconds to debounce bridge IPv6 changes before updating AAAA.',
    )
    parser.add_argument(
        '--ipv6-absence-grace',
        type=float,
        default=IPV6_ABSENCE_GRACE_SECONDS,
        help='Seconds a bridge must lack a non-deprecated global /64 before deleting AAAA.',
    )
    parser.add_argument(
        '--backoff',
        type=_parse_backoff,
        default=BACKOFF_SCHEDULE,
        help='Comma-separated retry backoff schedule in seconds.',
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
        stream=sys.stderr,
    )
    args = _build_parser().parse_args(argv)
    config = Config.load(args.config)
    token = load_token(args.token_file)
    client = CloudflareClient(token, api_base=args.api_base)
    reconciler = Reconciler(
        config,
        client,
        ipv6_debounce=args.ipv6_debounce,
        ipv6_absence_grace=args.ipv6_absence_grace,
        backoff_schedule=args.backoff,
    )
    watcher = NetlinkWatcher()
    try:
        log.info(
            'starting kluster-ddns for zone %s (%d target(s), wan=%s)',
            config.zone,
            len(config.targets),
            config.wan_interface,
        )
        run_loop(watcher, reconciler)
    finally:
        watcher.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
