#!/usr/bin/env python3
"""Worker IPv6 reconciler: watches the worker's host interface over netlink and syncs Cilium LBIPAM and home-prefix egress deny via Server-Side Apply.

**A program of its own.** `k8s-base` renders this file verbatim into an
immutable ConfigMap (`components.cilium.worker_gua_sync`), and the pinned
Python runtime runs it with `python -I -B`. It imports nothing of `kluster`
and nothing third-party: a test holds the imports to the standard library
alone.

**Two projections over one read-only `AF_NETLINK` address table.** The daemon
locates the interface holding `--worker-ipv4` via `RTM_GETADDR` and watches
`RTMGRP_IPV4_IFADDR | RTMGRP_IPV6_IFADDR` alongside a periodic full reconcile:

1.  **Inbound load-balancer GUA (`select_lb_gua`)**: the single preferred
    non-ULA global IPv6 address on that interface matching the modified EUI-64
    interface identifier of `--worker-mac` (excluding `IFA_F_TENTATIVE`,
    `IFA_F_DADFAILED`, `IFA_F_DEPRECATED`, and `preferred_lft == 0`).
2.  **Delegated-prefix egress deny (`select_home_prefixes`)**: every non-ULA
    global IPv6 address on that interface with `0 < prefixlen <= 64` and not
    `IFA_F_DADFAILED` — explicitly including `IFA_F_DEPRECATED`,
    `IFA_F_TENTATIVE`, and non-EUI-64 addresses — masked to
    `/min(prefixlen, delegated_prefix_len)` (refusing any prefix shorter than
    `/48`), deduplicated, and sorted canonically.

**Single-writer Server-Side Apply (`PATCH` only, never `POST`).** Both
`CiliumCIDRGroup/home-delegated-prefix` and
`CiliumLoadBalancerIPPool/worker-v6` are created and updated strictly through
`PATCH ?fieldManager=worker-gua-sync&force=true` with
`Content-Type: application/apply-patch+yaml`, matching Kubernetes RBAC rules
scoped by `resourceNames`.

**Fail-closed home-prefix retention.** When the worker interface temporarily
reports zero qualifying global IPv6 addresses, an existing non-empty
`CiliumCIDRGroup/home-delegated-prefix` is never cleared (retaining the last
known prefix set with `home_deny_ready=0`, `home_deny_stale=1`). On a cold
boot with no prior group and no global IPv6, the group is left unpopulated
(`home_deny_ready=0`, `home_deny_stale=0`, `home_deny_prefix_count=0`) rather
than denying public IPv6 cluster-wide.

**Isolated Cilium `v1.20.4` LBIPAM `sharingIndex` workaround.**
`CiliumSharingIndexWorkaround` encapsulates the rotation sequence:
widen `worker-v6` to `[old/128..., new/128]` while any target Service
holds an old IPv6 address in `status.loadBalancer.ingress`, SSA-patch
`Gateway/wan-gw.spec.addresses` and every `SiteForward` Service's
`lbipam.cilium.io/ips` annotation (skipping Cilium's generated Gateway
Service) so `stripInvalidAllocations` evicts the emptied cluster from
`ipam.sharingIndex`, wait until every target Service drops the old IPv6
address (including when `preferred_gua` is temporarily absent during DAD
or an IPv6 outage), and only then shrink `worker-v6` to `[new/128]` (or
`[]` on zero GUA). Removal condition: once an upgraded Cilium fixes
`deleteRangeAllocations` to evict emptied clusters from
`ipam.sharingIndex`, remove `patch_bindings` and `worker-gua-sync`'s
`Gateway`/`Service` `patch` RBAC.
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
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_address
from pathlib import Path
from types import FrameType
from typing import Any, ClassVar, Literal, Protocol, cast, final

__all__ = (
    'BACKOFF_SCHEDULE',
    'DEFAULT_RECONCILE_INTERVAL_SECONDS',
    'FIELD_MANAGER',
    'GATEWAY_NAME_LABEL',
    'HTTP_TIMEOUT_SECONDS',
    'IFA_ADDRESS',
    'IFA_CACHEINFO',
    'IFA_FLAGS',
    'IFA_F_DADFAILED',
    'IFA_F_DEPRECATED',
    'IFA_F_TENTATIVE',
    'IFA_LOCAL',
    'LB_IPAM_IPS',
    'METRIC_HOME_DENY_PREFIX_COUNT',
    'METRIC_HOME_DENY_READY',
    'METRIC_HOME_DENY_STALE',
    'METRIC_LB_READY',
    'METRIC_RECONCILE_SUCCESS',
    'MIN_DENY_PREFIX_LEN',
    'NLMSG_DONE',
    'NLMSG_ERROR',
    'NLMSG_NOOP',
    'NLMSG_OVERRUN',
    'NLM_F_DUMP',
    'NLM_F_REQUEST',
    'ROTATION_POLL_SECONDS',
    'RTMGRP_IPV4_IFADDR',
    'RTMGRP_IPV6_IFADDR',
    'RTM_DELADDR',
    'RTM_GETADDR',
    'RTM_NEWADDR',
    'RT_SCOPE_UNIVERSE',
    'SSA_CONTENT_TYPE',
    'AddrEvent',
    'AddrRecord',
    'AddressTable',
    'CiliumSharingIndexWorkaround',
    'DumpDone',
    'K8sApi',
    'K8sClient',
    'K8sError',
    'MetricsSnapshot',
    'MetricsState',
    'NetlinkError',
    'NetlinkMessage',
    'NetlinkSocket',
    'NetlinkWatcher',
    'ReconcileOutcome',
    'Reconciler',
    'SyncConfig',
    'build_getaddr_request',
    'eui64_iid',
    'main',
    'parse_netlink_messages',
    'reconcile_home_deny',
    'run_loop',
    'select_home_prefixes',
    'select_lb_gua',
    'start_metrics_server',
)

log = logging.getLogger('worker-gua-sync')

#: Server-Side Apply field manager name and wire media type.
FIELD_MANAGER = 'worker-gua-sync'
SSA_CONTENT_TYPE = 'application/apply-patch+yaml'

#: Service annotation and Gateway-owned Service label read/written during LB sync.
LB_IPAM_IPS = 'lbipam.cilium.io/ips'
GATEWAY_NAME_LABEL = 'gateway.networking.k8s.io/gateway-name'

#: Shortest prefix length ever permitted in `CiliumCIDRGroup/home-delegated-prefix`.
MIN_DENY_PREFIX_LEN = 48

#: Default periodic reconcile interval, fast mid-rotation poll interval, and API retry backoff (seconds).
DEFAULT_RECONCILE_INTERVAL_SECONDS = 60.0
ROTATION_POLL_SECONDS = 2.0
BACKOFF_SCHEDULE: tuple[float, ...] = (5.0, 10.0, 20.0, 40.0, 60.0)

#: Per-request HTTP timeout (seconds) for kube-apiserver calls.
HTTP_TIMEOUT_SECONDS = 15.0

#: Prometheus gauge names exposed on `/metrics`.
METRIC_LB_READY = 'worker_gua_sync_lb_ready'
METRIC_HOME_DENY_READY = 'worker_gua_sync_home_deny_ready'
METRIC_HOME_DENY_STALE = 'worker_gua_sync_home_deny_stale'
METRIC_HOME_DENY_PREFIX_COUNT = 'worker_gua_sync_home_deny_prefix_count'
METRIC_RECONCILE_SUCCESS = 'worker_gua_sync_reconcile_success'

#: Where Kubernetes mounts the pod's projected ServiceAccount token and CA bundle.
_SERVICE_ACCOUNT = Path('/var/run/secrets/kubernetes.io/serviceaccount')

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
_IID_MASK = (1 << 64) - 1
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


def _is_global_non_ula(addr: IPv6Address) -> bool:
    """Whether `addr` is a unicast non-ULA, non-link-local global IPv6 address (including RFC 3849 test ranges)."""
    if addr in _ULA_PREFIX or addr in _LINK_LOCAL_PREFIX:
        return False
    if addr.is_loopback or addr.is_unspecified or addr.is_multicast:
        return False
    return addr.ipv4_mapped is None


def _as_mapping(value: object) -> Mapping[str, Any] | None:
    return cast('Mapping[str, Any]', value) if isinstance(value, Mapping) else None


def _as_list(value: object) -> list[Any] | None:
    return cast('list[Any]', value) if isinstance(value, list) else None


def _managed_by(obj: Mapping[str, Any], manager: str) -> bool:
    """Whether `obj` is already managed by `manager` (or carries no `managedFields` metadata)."""
    meta = _as_mapping(obj.get('metadata'))
    if meta is None:
        return False
    fields = _as_list(meta.get('managedFields'))
    if fields is None:
        return True
    return any((entry := _as_mapping(item)) is not None and entry.get('manager') == manager for item in fields)


# ---------------------------------------------------------------------------
# Linux Netlink (`NETLINK_ROUTE` address state)
# ---------------------------------------------------------------------------


@final
@dataclass(frozen=True)
class AddrRecord:
    """One IPv4 or IPv6 address held on a kernel interface."""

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
    """Parsed `NLMSG_DONE` terminating a multipart dump."""

    seq: int


@final
@dataclass(frozen=True)
class NetlinkError:
    """Parsed `NLMSG_ERROR` (negative errno, or 0 for ACK)."""

    seq: int
    code: int


NetlinkMessage = AddrEvent | DumpDone | NetlinkError


def build_getaddr_request(seq: int, family: int = socket.AF_UNSPEC) -> bytes:
    """Build an `RTM_GETADDR` multipart dump request for `family` (`AF_UNSPEC` dumps both IPv4 and IPv6)."""
    length = _NLMSGHDR.size + _IFADDRMSG.size
    header = _NLMSGHDR.pack(length, RTM_GETADDR, NLM_F_REQUEST | NLM_F_DUMP, seq, 0)
    body = _IFADDRMSG.pack(family, 0, 0, 0, 0)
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
        self._by_key: dict[tuple[int, int, IPv4Address | IPv6Address], AddrRecord] = {}
        for record in records:
            self._by_key[(record.ifindex, record.family, record.address)] = record

    def apply(self, event: AddrEvent) -> None:
        """Apply one `RTM_NEWADDR` or `RTM_DELADDR` event."""
        key = (event.ifindex, event.family, event.address)
        if event.kind == 'del':
            self._by_key.pop(key, None)
            return
        self._by_key[key] = AddrRecord(
            ifindex=event.ifindex,
            family=event.family,
            address=event.address,
            prefixlen=event.prefixlen,
            scope=event.scope,
            flags=event.flags,
            preferred_lft=event.preferred_lft,
            cstamp=event.cstamp,
        )

    def replace(self, records: Iterable[AddrRecord]) -> None:
        """Replace the entire table atomically from a completed dump."""
        self._by_key = {(r.ifindex, r.family, r.address): r for r in records}

    def interface_for_ipv4(self, worker_ipv4: IPv4Address) -> int | None:
        """Return the interface index holding `worker_ipv4`, or `None` if absent."""
        matches = sorted(
            record.ifindex
            for record in self._by_key.values()
            if record.family == socket.AF_INET and record.address == worker_ipv4
        )
        return matches[0] if matches else None

    def ipv6_for_ifindex(self, ifindex: int) -> list[AddrRecord]:
        """Return all IPv6 address records currently held on `ifindex`."""
        return [
            record for record in self._by_key.values() if record.ifindex == ifindex and record.family == socket.AF_INET6
        ]


def select_lb_gua(records: Iterable[AddrRecord], worker_mac: str) -> str | None:
    """Select the single preferred non-ULA global EUI-64 IPv6 address for LBIPAM, or `None` if absent.

    Ignores deprecated (`IFA_F_DEPRECATED` or `preferred_lft == 0`), tentative
    (`IFA_F_TENTATIVE`), failed DAD (`IFA_F_DADFAILED`), ULA (`fc00::/7`),
    non-universe scope, and non-EUI-64 addresses.
    """
    target_iid = eui64_iid(worker_mac)
    candidates: list[tuple[int, int, str, IPv6Address]] = []
    for record in records:
        if record.family != socket.AF_INET6 or record.scope != RT_SCOPE_UNIVERSE:
            continue
        if record.flags & (IFA_F_TENTATIVE | IFA_F_DADFAILED | IFA_F_DEPRECATED):
            continue
        if record.preferred_lft is not None and record.preferred_lft == 0:
            continue
        addr = record.address
        if not isinstance(addr, IPv6Address) or not _is_global_non_ula(addr):
            continue
        if (int(addr) & _IID_MASK) != target_iid:
            continue
        pref_rank = -(record.preferred_lft if record.preferred_lft is not None else 0)
        candidates.append((pref_rank, -record.cstamp, str(addr), addr))
    if not candidates:
        return None
    candidates.sort()
    return str(candidates[0][3])


def select_home_prefixes(records: Iterable[AddrRecord], delegated_prefix_len: int) -> list[str]:
    """Derive the canonical sorted list of home delegated IPv6 prefixes to deny to cluster pods.

    Includes every `AF_INET6`, `RT_SCOPE_UNIVERSE`, non-ULA, non-`IFA_F_DADFAILED`
    address with `0 < prefixlen <= 64` — explicitly keeping `IFA_F_DEPRECATED`,
    `IFA_F_TENTATIVE`, and non-EUI-64 addresses so prefix rotations never open a
    gap during overlap or DAD. Masks each address to
    `/min(prefixlen, delegated_prefix_len)` and refuses any prefix shorter than
    `/48`.
    """
    if not MIN_DENY_PREFIX_LEN <= delegated_prefix_len <= _IPV6_PREFIXLEN_64:
        raise ValueError(
            f'delegated_prefix_len must be between {MIN_DENY_PREFIX_LEN} and {_IPV6_PREFIXLEN_64}, '
            f'got {delegated_prefix_len}'
        )
    networks: set[IPv6Network] = set()
    for record in records:
        if record.family != socket.AF_INET6 or record.scope != RT_SCOPE_UNIVERSE:
            continue
        if record.flags & IFA_F_DADFAILED:
            continue
        if record.prefixlen <= 0 or record.prefixlen > _IPV6_PREFIXLEN_64:
            continue
        addr = record.address
        if not isinstance(addr, IPv6Address) or not _is_global_non_ula(addr):
            continue
        target_len = min(record.prefixlen, delegated_prefix_len)
        if target_len < MIN_DENY_PREFIX_LEN:
            raise ValueError(
                f'refusing home deny prefix shorter than /{MIN_DENY_PREFIX_LEN}: /{target_len} from {addr}/{record.prefixlen}'
            )
        networks.add(IPv6Network((addr, target_len), strict=False))
    return [str(net) for net in sorted(networks)]


class NetlinkSocket(Protocol):
    """Minimal socket interface used by `NetlinkWatcher`."""

    def fileno(self) -> int: ...
    def recv(self, bufsize: int, /) -> bytes: ...
    def sendall(self, data: bytes, /) -> None: ...
    def close(self) -> None: ...


class NetlinkWatcher:
    """Read-only `AF_NETLINK` (`NETLINK_ROUTE`) socket maintaining an `AddressTable`."""

    def __init__(self, *, sock: NetlinkSocket | None = None) -> None:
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
        self.table = AddressTable()

    def fileno(self) -> int:
        return self._sock.fileno()

    def close(self) -> None:
        self._sock.close()

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _drain_pending(self) -> None:
        while True:
            try:
                _ = self._sock.recv(_NETLINK_RECV_SIZE)
            except BlockingIOError:
                return
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return
                if exc.errno == errno.ENOBUFS:
                    continue
                raise

    def refresh_dump(self) -> None:
        """Issue `RTM_GETADDR` (`AF_UNSPEC`) and atomically rebuild `self.table` from the multipart reply."""
        seq = self._next_seq()
        self._sock.sendall(build_getaddr_request(seq, socket.AF_UNSPEC))
        staged: dict[tuple[int, int, IPv4Address | IPv6Address], AddrRecord] = {}
        while True:
            try:
                data = self._sock.recv(_NETLINK_RECV_SIZE)
            except BlockingIOError:
                sel = selectors.DefaultSelector()
                try:
                    _ = sel.register(self._sock.fileno(), selectors.EVENT_READ)
                    ready = sel.select(timeout=5.0)
                finally:
                    sel.close()
                if not ready:
                    raise TimeoutError('timed out waiting for RTM_GETADDR dump') from None
                continue
            except OSError as exc:
                if exc.errno == errno.ENOBUFS:
                    log.warning('netlink receive buffer overrun during dump; draining and restarting')
                    self._drain_pending()
                    seq = self._next_seq()
                    staged.clear()
                    self._sock.sendall(build_getaddr_request(seq, socket.AF_UNSPEC))
                    continue
                raise

            done = False
            for message in parse_netlink_messages(data):
                if isinstance(message, DumpDone):
                    if message.seq == seq:
                        done = True
                elif isinstance(message, NetlinkError):
                    if message.seq == seq and message.code != 0:
                        raise OSError(-message.code, f'netlink RTM_GETADDR error: {message.code}')
                elif message.kind == 'new':
                    staged[(message.ifindex, message.family, message.address)] = AddrRecord(
                        ifindex=message.ifindex,
                        family=message.family,
                        address=message.address,
                        prefixlen=message.prefixlen,
                        scope=message.scope,
                        flags=message.flags,
                        preferred_lft=message.preferred_lft,
                        cstamp=message.cstamp,
                    )
                else:
                    staged.pop((message.ifindex, message.family, message.address), None)
            if done:
                self.table.replace(staged.values())
                return

    def read_events(self) -> bool:
        """Drain all queued netlink notifications; return whether any address state changed."""
        changed = False
        while True:
            try:
                data = self._sock.recv(_NETLINK_RECV_SIZE)
            except BlockingIOError:
                return changed
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return changed
                if exc.errno == errno.ENOBUFS:
                    log.warning('netlink receive buffer overrun; resyncing address table')
                    self._drain_pending()
                    self.refresh_dump()
                    return True
                raise
            for message in parse_netlink_messages(data):
                if isinstance(message, AddrEvent):
                    self.table.apply(message)
                    changed = True


# ---------------------------------------------------------------------------
# Kubernetes Server-Side Apply client (`PATCH` only — never `POST`)
# ---------------------------------------------------------------------------


class K8sError(RuntimeError):
    """Sanitized kube-apiserver request error (never carries bearer tokens)."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class K8sApi(Protocol):
    """Minimal Kubernetes REST interface used by the reconciler (strictly GET + SSA PATCH)."""

    def get(self, path: str) -> Mapping[str, Any] | None: ...
    def ssa_patch(self, path: str, body: Mapping[str, Any]) -> Mapping[str, Any]: ...


class K8sClient:
    """In-cluster kube-apiserver client using projected ServiceAccount tokens and SSA PATCH."""

    def __init__(
        self,
        server: str,
        *,
        credentials: Path = _SERVICE_ACCOUNT,
        timeout: float = HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self._server = server.rstrip('/')
        self._credentials = credentials
        self._timeout = timeout

    def __repr__(self) -> str:
        return f'K8sClient(server={self._server!r})'

    @staticmethod
    def in_cluster() -> K8sClient:
        """Build a client from `KUBERNETES_SERVICE_HOST` / `KUBERNETES_SERVICE_PORT`."""
        host = os.environ['KUBERNETES_SERVICE_HOST']
        port = os.environ['KUBERNETES_SERVICE_PORT']
        url = f'https://[{host}]:{port}' if ':' in host else f'https://{host}:{port}'
        return K8sClient(url)

    def _token(self) -> str:
        # Re-read every call so kubelet projected token rotation is followed automatically.
        token = (self._credentials / 'token').read_text(encoding='utf-8').strip()
        if not token:
            raise K8sError('serviceaccount token file is empty')
        return token

    def _ssl_context(self) -> ssl.SSLContext | None:
        if self._server.startswith('http://'):
            return None
        return ssl.create_default_context(cafile=str(self._credentials / 'ca.crt'))

    def _request(
        self,
        method: Literal['GET', 'PATCH'],
        path: str,
        *,
        body: Mapping[str, Any] | None = None,
        allow_404: bool = False,
    ) -> Mapping[str, Any] | None:
        token = self._token()
        headers: dict[str, str] = {
            'Authorization': f'Bearer {token}',
            'Accept': 'application/json',
        }
        payload: bytes | None = None
        if body is not None:
            headers['Content-Type'] = SSA_CONTENT_TYPE
            payload = json.dumps(body, separators=(',', ':')).encode('utf-8')
        request = urllib.request.Request(f'{self._server}{path}', data=payload, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self._timeout, context=self._ssl_context()) as response:
                decoded: Any = json.load(response)
        except urllib.error.HTTPError as exc:
            if allow_404 and exc.code == 404:
                return None
            detail = ''
            with contextlib.suppress(Exception):
                detail = exc.read(512).decode('utf-8', errors='replace').strip()
            detail = detail.replace(token, '<redacted>')
            raise K8sError(f'{method} {path} returned HTTP {exc.code}: {detail}', status=exc.code) from None
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError) as exc:
            message = str(exc).replace(token, '<redacted>')
            raise K8sError(f'{method} {path} failed: {type(exc).__name__}: {message}') from None
        mapping = _as_mapping(decoded)
        if mapping is None:
            raise K8sError(f'{method} {path} returned non-object JSON')
        return mapping

    def get(self, path: str) -> Mapping[str, Any] | None:
        """GET `path`, returning `None` on HTTP 404."""
        return self._request('GET', path, allow_404=True)

    def ssa_patch(self, path: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
        """Server-Side Apply `PATCH` `path` with `fieldManager=worker-gua-sync&force=true` (never `POST`)."""
        sep = '&' if '?' in path else '?'
        query = urllib.parse.urlencode({'fieldManager': FIELD_MANAGER, 'force': 'true'})
        result = self._request('PATCH', f'{path}{sep}{query}', body=body, allow_404=False)
        if result is None:
            raise K8sError(f'PATCH {path} returned empty response')
        return result


# ---------------------------------------------------------------------------
# Reconciler: home-prefix deny + isolated Cilium sharingIndex LB layer
# ---------------------------------------------------------------------------


@final
@dataclass(frozen=True, kw_only=True)
class SyncConfig:
    """Static runtime parameters supplied on the command line."""

    worker_ipv4: str
    worker_mac: str
    delegated_prefix_len: int
    cidr_group: str
    pool_v6: str
    lb_pool_label: str
    lb_pool_value: str
    gateway_namespace: str
    gateway_name: str

    def __post_init__(self) -> None:
        _ = IPv4Address(self.worker_ipv4)
        _ = eui64_iid(self.worker_mac)
        if not MIN_DENY_PREFIX_LEN <= self.delegated_prefix_len <= _IPV6_PREFIXLEN_64:
            raise ValueError(
                f'delegated_prefix_len must be between {MIN_DENY_PREFIX_LEN} and {_IPV6_PREFIXLEN_64}, '
                f'got {self.delegated_prefix_len}'
            )
        for name, value in (
            ('cidr_group', self.cidr_group),
            ('pool_v6', self.pool_v6),
            ('lb_pool_label', self.lb_pool_label),
            ('lb_pool_value', self.lb_pool_value),
            ('gateway_namespace', self.gateway_namespace),
            ('gateway_name', self.gateway_name),
        ):
            if not value or value.strip() != value:
                raise ValueError(f'{name} must be a non-empty string without surrounding whitespace')


@final
@dataclass(frozen=True)
class MetricsSnapshot:
    """Point-in-time metrics exposed on `/metrics`."""

    lb_ready: int = 0
    home_deny_ready: int = 0
    home_deny_stale: int = 0
    home_deny_prefix_count: int = 0
    reconcile_success: int = 0


class MetricsState:
    """Thread-safe container serving Prometheus text exposition."""

    def __init__(self, initial: MetricsSnapshot | None = None) -> None:
        self._lock = threading.Lock()
        self._snapshot = initial or MetricsSnapshot()

    def snapshot(self) -> MetricsSnapshot:
        with self._lock:
            return self._snapshot

    def set(self, snapshot: MetricsSnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot

    def render(self) -> str:
        snap = self.snapshot()
        lines = (
            f'# HELP {METRIC_LB_READY} 1 when preferred worker EUI-64 GUA is observed and LB resources converged, 0 otherwise.',
            f'# TYPE {METRIC_LB_READY} gauge',
            f'{METRIC_LB_READY} {snap.lb_ready}',
            f'# HELP {METRIC_HOME_DENY_READY} 1 when at least one live home delegated prefix is enforced in CiliumCIDRGroup, 0 otherwise.',
            f'# TYPE {METRIC_HOME_DENY_READY} gauge',
            f'{METRIC_HOME_DENY_READY} {snap.home_deny_ready}',
            f'# HELP {METRIC_HOME_DENY_STALE} 1 when transient zero-GUA retained a prior non-empty CiliumCIDRGroup fail-closed, 0 otherwise.',
            f'# TYPE {METRIC_HOME_DENY_STALE} gauge',
            f'{METRIC_HOME_DENY_STALE} {snap.home_deny_stale}',
            f'# HELP {METRIC_HOME_DENY_PREFIX_COUNT} Number of delegated prefixes currently enforced in CiliumCIDRGroup.',
            f'# TYPE {METRIC_HOME_DENY_PREFIX_COUNT} gauge',
            f'{METRIC_HOME_DENY_PREFIX_COUNT} {snap.home_deny_prefix_count}',
            f'# HELP {METRIC_RECONCILE_SUCCESS} 1 when the latest reconcile completed without API or projection errors, 0 otherwise.',
            f'# TYPE {METRIC_RECONCILE_SUCCESS} gauge',
            f'{METRIC_RECONCILE_SUCCESS} {snap.reconcile_success}',
        )
        return '\n'.join(lines) + '\n'


def _extract_external_cidrs(obj: Mapping[str, Any] | None) -> list[str]:
    if obj is None:
        return []
    spec = _as_mapping(obj.get('spec'))
    if spec is None:
        return []
    raw = _as_list(spec.get('externalCIDRs'))
    if raw is None:
        return []
    return [item for item in raw if isinstance(item, str)]


def reconcile_home_deny(api: K8sApi, cfg: SyncConfig, live_prefixes: Sequence[str]) -> tuple[bool, bool, int]:
    """Reconcile `CiliumCIDRGroup/<cidr_group>` fail-closed.

    Returns `(home_deny_ready, home_deny_stale, prefix_count)`.
    """
    path = f'/apis/cilium.io/v2/ciliumcidrgroups/{cfg.cidr_group}'
    existing = api.get(path)
    existing_cidrs = _extract_external_cidrs(existing)

    if live_prefixes:
        desired = list(live_prefixes)
        if existing is None or existing_cidrs != desired or not _managed_by(existing, FIELD_MANAGER):
            log.info('applying CiliumCIDRGroup/%s externalCIDRs=%s', cfg.cidr_group, desired)
            _ = api.ssa_patch(
                path,
                {
                    'apiVersion': 'cilium.io/v2',
                    'kind': 'CiliumCIDRGroup',
                    'metadata': {'name': cfg.cidr_group},
                    'spec': {'externalCIDRs': desired},
                },
            )
        return (True, False, len(desired))

    # Zero live global prefixes: fail-closed retention if non-empty, uncreated/empty on cold boot.
    if existing_cidrs:
        log.warning(
            'zero live global IPv6 prefixes observed; retaining existing CiliumCIDRGroup/%s (%s) fail-closed',
            cfg.cidr_group,
            existing_cidrs,
        )
        return (False, True, len(existing_cidrs))
    return (False, False, 0)


class CiliumSharingIndexWorkaround:
    """Isolated LB rotation layer working around Cilium `v1.20.4` LBIPAM `sharingIndex` leak.

    **Defect.** When a `CiliumLoadBalancerIPPool` shrinks directly, Cilium
    `v1.20.4` `deleteRangeAllocations` does not evict emptied clusters from
    `ipam.sharingIndex`, leaving shared Services blocked on the rotated address
    until `cilium-operator` restarts. Explicitly patching `Gateway/wan-gw`
    `spec.addresses` and `SiteForward` Services' `lbipam.cilium.io/ips`
    triggers `stripInvalidAllocations`, which evicts the old cluster cleanly.

    **Boundary.** This class (`reconcile_lb` `patch_bindings`), the
    `Role`/`RoleBinding` on `Gateway/wan-gw` in `WorkerGuaSync`, and the
    per-namespace `Role`/`RoleBinding` on `<row.name>-internet` emitted by
    `kluster.components.apps.exposure.port`.

    **Removal condition.** Once an upgraded Cilium fixes
    `deleteRangeAllocations` to evict emptied clusters from
    `ipam.sharingIndex`, delete `patch_bindings` and its `Gateway`/`Service`
    `patch` RBAC; `CiliumCIDRGroup` sync, `worker-v6` pool maintenance, and
    `k8s-base`/`apps` declarations stay unchanged.
    """

    @staticmethod
    def _list_worker_lb_services(
        api: K8sApi, cfg: SyncConfig
    ) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
        selector = urllib.parse.urlencode({'labelSelector': f'{cfg.lb_pool_label}={cfg.lb_pool_value}'})
        listing = api.get(f'/api/v1/services?{selector}')
        if listing is None:
            return [], []
        items = _as_list(listing.get('items')) or []
        targets: list[Mapping[str, Any]] = []
        site_forwards: list[Mapping[str, Any]] = []
        for item in items:
            svc = _as_mapping(item)
            if svc is None:
                continue
            spec = _as_mapping(svc.get('spec'))
            if spec is None or spec.get('type') != 'LoadBalancer':
                continue
            targets.append(svc)
            meta = _as_mapping(svc.get('metadata'))
            labels = _as_mapping(meta.get('labels')) if meta is not None else None
            if labels is None or GATEWAY_NAME_LABEL not in labels:
                site_forwards.append(svc)
        return targets, site_forwards

    @staticmethod
    def _service_label(svc: Mapping[str, Any]) -> str:
        meta = _as_mapping(svc.get('metadata'))
        ns = meta.get('namespace') if meta is not None else None
        name = meta.get('name') if meta is not None else None
        if isinstance(ns, str) and isinstance(name, str):
            return f'{ns}/{name}'
        return '<unknown-service>'

    @staticmethod
    def _service_v6(svc: Mapping[str, Any]) -> set[str]:
        found: set[str] = set()
        status = _as_mapping(svc.get('status'))
        lb = _as_mapping(status.get('loadBalancer')) if status is not None else None
        ingress = _as_list(lb.get('ingress')) if lb is not None else None
        if ingress is None:
            return found
        for entry in ingress:
            entry_map = _as_mapping(entry)
            raw_ip = entry_map.get('ip') if entry_map is not None else None
            if not isinstance(raw_ip, str):
                continue
            with contextlib.suppress(ValueError):
                parsed = ip_address(raw_ip)
                if isinstance(parsed, IPv6Address):
                    found.add(str(parsed))
        return found

    @classmethod
    def _allocated_v6(cls, services: Sequence[Mapping[str, Any]]) -> set[str]:
        found: set[str] = set()
        for svc in services:
            found.update(cls._service_v6(svc))
        return found

    @staticmethod
    def _ensure_pool_v6(api: K8sApi, cfg: SyncConfig, cidrs: Sequence[str], *, create_if_absent: bool) -> bool:
        path = f'/apis/cilium.io/v2/ciliumloadbalancerippools/{cfg.pool_v6}'
        existing = api.get(path)
        if existing is None and not create_if_absent:
            return False
        desired_blocks = [{'cidr': cidr} for cidr in cidrs]
        desired_selector = {'matchLabels': {cfg.lb_pool_label: cfg.lb_pool_value}}
        current_spec = _as_mapping(existing.get('spec')) if existing is not None else None
        current_blocks = _as_list(current_spec.get('blocks')) if current_spec is not None else None
        current_selector = _as_mapping(current_spec.get('serviceSelector')) if current_spec is not None else None
        if (
            existing is not None
            and current_blocks == desired_blocks
            and current_selector == desired_selector
            and _managed_by(existing, FIELD_MANAGER)
        ):
            return False
        log.info('applying CiliumLoadBalancerIPPool/%s blocks=%s', cfg.pool_v6, list(cidrs))
        _ = api.ssa_patch(
            path,
            {
                'apiVersion': 'cilium.io/v2',
                'kind': 'CiliumLoadBalancerIPPool',
                'metadata': {'name': cfg.pool_v6},
                'spec': {'blocks': desired_blocks, 'serviceSelector': desired_selector},
            },
        )
        return True

    @staticmethod
    def patch_bindings(
        api: K8sApi,
        cfg: SyncConfig,
        site_forward_services: Sequence[Mapping[str, Any]],
        addresses: Sequence[str],
    ) -> bool:
        """SSA-patch `Gateway/wan-gw` and `SiteForward` Services for the Cilium `sharingIndex` workaround."""
        changed = False
        gw_path = f'/apis/gateway.networking.k8s.io/v1/namespaces/{cfg.gateway_namespace}/gateways/{cfg.gateway_name}'
        existing_gw = api.get(gw_path)
        if existing_gw is None:
            raise K8sError(f'Gateway/{cfg.gateway_namespace}/{cfg.gateway_name} not found', status=404)
        desired_gw_addrs = [{'type': 'IPAddress', 'value': addr} for addr in addresses]
        gw_spec = _as_mapping(existing_gw.get('spec'))
        current_gw_addrs = _as_list(gw_spec.get('addresses')) if gw_spec is not None else None
        if current_gw_addrs != desired_gw_addrs or not _managed_by(existing_gw, FIELD_MANAGER):
            log.info(
                'applying Gateway/%s/%s spec.addresses=%s', cfg.gateway_namespace, cfg.gateway_name, list(addresses)
            )
            _ = api.ssa_patch(
                gw_path,
                {
                    'apiVersion': 'gateway.networking.k8s.io/v1',
                    'kind': 'Gateway',
                    'metadata': {'name': cfg.gateway_name, 'namespace': cfg.gateway_namespace},
                    'spec': {'addresses': desired_gw_addrs},
                },
            )
            changed = True

        desired_ips = ','.join(addresses)
        for svc in site_forward_services:
            meta = _as_mapping(svc.get('metadata'))
            if meta is None:
                continue
            ns, name = meta.get('namespace'), meta.get('name')
            if not isinstance(ns, str) or not isinstance(name, str):
                continue
            annotations = _as_mapping(meta.get('annotations'))
            current_ips = annotations.get(LB_IPAM_IPS) if annotations is not None else None
            if current_ips == desired_ips and _managed_by(svc, FIELD_MANAGER):
                continue
            log.info('applying Service/%s/%s %s=%s', ns, name, LB_IPAM_IPS, desired_ips)
            _ = api.ssa_patch(
                f'/api/v1/namespaces/{ns}/services/{name}',
                {
                    'apiVersion': 'v1',
                    'kind': 'Service',
                    'metadata': {'name': name, 'namespace': ns, 'annotations': {LB_IPAM_IPS: desired_ips}},
                },
            )
            changed = True
        return changed

    @classmethod
    def reconcile_lb(cls, api: K8sApi, cfg: SyncConfig, preferred_gua: str | None) -> tuple[bool, bool]:
        """Reconcile `worker-v6`, `Gateway/wan-gw`, and `SiteForward` Services.

        Returns `(lb_ready, rotation_pending)`.
        """
        targets, site_forwards = cls._list_worker_lb_services(api, cfg)

        if preferred_gua is None:
            old_v6 = cls._allocated_v6(targets)
            if old_v6:
                _ = cls._ensure_pool_v6(
                    api,
                    cfg,
                    [f'{ip}/128' for ip in sorted(old_v6, key=IPv6Address)],
                    create_if_absent=False,
                )
            bindings_changed = cls.patch_bindings(api, cfg, site_forwards, [cfg.worker_ipv4])
            refreshed_targets = targets
            if old_v6 or bindings_changed:
                refreshed_targets, _ = cls._list_worker_lb_services(api, cfg)
            remaining_old = cls._allocated_v6(refreshed_targets)
            if remaining_old:
                log.info(
                    'no preferred worker GUA; waiting for old IPv6 %s to leave Service status before shrinking %s',
                    sorted(remaining_old),
                    cfg.pool_v6,
                )
                return (False, True)
            _ = cls._ensure_pool_v6(api, cfg, [], create_if_absent=False)
            return (False, False)

        old_v6 = {ip for ip in cls._allocated_v6(targets) if ip != preferred_gua}
        # Widen `worker-v6` to `<new>/128` plus any `<old>/128` still allocated to a target Service.
        widened = [f'{ip}/128' for ip in sorted({*old_v6, preferred_gua}, key=IPv6Address)]
        pool_changed = cls._ensure_pool_v6(api, cfg, widened, create_if_absent=True)

        # SSA-patch `Gateway/wan-gw` and every `SiteForward` Service to `[worker_ipv4, preferred_gua]`.
        bindings_changed = cls.patch_bindings(api, cfg, site_forwards, [cfg.worker_ipv4, preferred_gua])

        # Refresh Service status after any pool/binding change or while evicting an old IPv6 address.
        refreshed_targets = targets
        if old_v6 or pool_changed or bindings_changed:
            refreshed_targets, _ = cls._list_worker_lb_services(api, cfg)

        remaining_old = {ip for ip in cls._allocated_v6(refreshed_targets) if ip != preferred_gua}
        if remaining_old:
            log.info('rotation in progress; waiting for old IPv6 %s to leave Service status', sorted(remaining_old))
            return (False, True)

        if old_v6:
            _ = cls._ensure_pool_v6(api, cfg, [f'{preferred_gua}/128'], create_if_absent=True)

        if not refreshed_targets:
            log.info('waiting for worker-pool LoadBalancer Services before marking LB ready')
            return (False, True)

        unassigned = [cls._service_label(svc) for svc in refreshed_targets if preferred_gua not in cls._service_v6(svc)]
        if unassigned:
            log.info('waiting for %s to receive IPv6 %s in status.loadBalancer.ingress', unassigned, preferred_gua)
            return (False, True)

        return (True, False)


@final
@dataclass(frozen=True)
class ReconcileOutcome:
    """Result of one reconcile pass."""

    snapshot: MetricsSnapshot
    rotation_pending: bool
    ok: bool


class Reconciler:
    """Drives both projections against the Kubernetes API and updates `MetricsState`."""

    def __init__(self, api: K8sApi, cfg: SyncConfig, metrics: MetricsState) -> None:
        self._api = api
        self._cfg = cfg
        self._worker_ipv4 = IPv4Address(cfg.worker_ipv4)
        self._metrics = metrics

    def reconcile_table(self, table: AddressTable) -> ReconcileOutcome:
        """Project `table` and reconcile both `home-delegated-prefix` and LB resources."""
        ifindex = table.interface_for_ipv4(self._worker_ipv4)
        records = table.ipv6_for_ifindex(ifindex) if ifindex is not None else []
        return self.reconcile_records(records)

    def reconcile_records(self, records: Sequence[AddrRecord]) -> ReconcileOutcome:
        """Reconcile both projections from one interface's IPv6 `records`."""
        prev = self._metrics.snapshot()
        home_ready = prev.home_deny_ready
        home_stale = prev.home_deny_stale
        home_count = prev.home_deny_prefix_count
        lb_ready = prev.lb_ready
        rotation_pending = False
        errors = 0

        try:
            prefixes = select_home_prefixes(records, self._cfg.delegated_prefix_len)
            ready, stale, count = reconcile_home_deny(self._api, self._cfg, prefixes)
            home_ready, home_stale, home_count = int(ready), int(stale), count
        except (K8sError, OSError, ValueError, KeyError) as exc:
            errors += 1
            log.error('home-prefix deny reconcile failed: %s', exc)

        try:
            preferred = select_lb_gua(records, self._cfg.worker_mac)
            ready_lb, pending = CiliumSharingIndexWorkaround.reconcile_lb(self._api, self._cfg, preferred)
            lb_ready, rotation_pending = int(ready_lb), pending
        except (K8sError, OSError, ValueError, KeyError) as exc:
            errors += 1
            log.error('worker LB reconcile failed: %s', exc)

        ok = errors == 0
        snap = MetricsSnapshot(
            lb_ready=lb_ready,
            home_deny_ready=home_ready,
            home_deny_stale=home_stale,
            home_deny_prefix_count=home_count,
            reconcile_success=1 if ok else 0,
        )
        self._metrics.set(snap)
        return ReconcileOutcome(snapshot=snap, rotation_pending=rotation_pending, ok=ok)

    def record_failure(self) -> ReconcileOutcome:
        """Record a loop-level failure (such as netlink `OSError`), preserving prior readiness gauges."""
        prev = self._metrics.snapshot()
        snap = MetricsSnapshot(
            lb_ready=prev.lb_ready,
            home_deny_ready=prev.home_deny_ready,
            home_deny_stale=prev.home_deny_stale,
            home_deny_prefix_count=prev.home_deny_prefix_count,
            reconcile_success=0,
        )
        self._metrics.set(snap)
        return ReconcileOutcome(snapshot=snap, rotation_pending=False, ok=False)


# ---------------------------------------------------------------------------
# Prometheus `/metrics` server (bound strictly to `--listen-host`)
# ---------------------------------------------------------------------------


class _MetricsHandler(BaseHTTPRequestHandler):
    metrics_state: ClassVar[MetricsState]

    def do_GET(self) -> None:
        if self.path != '/metrics':
            self.send_error(404)
            return
        body = self.metrics_state.render().encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; version=0.0.4; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        _ = self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- parameter name is BaseHTTPRequestHandler's
        log.debug(format, *args)


class _IPv4MetricsServer(ThreadingHTTPServer):
    allow_reuse_address = True
    address_family = socket.AF_INET


class _IPv6MetricsServer(ThreadingHTTPServer):
    allow_reuse_address = True
    address_family = socket.AF_INET6


def start_metrics_server(host: str, port: int, state: MetricsState) -> ThreadingHTTPServer:
    """Bind a Prometheus `/metrics` HTTP server strictly to `(host, port)` and serve on a daemon thread."""
    handler = type('Handler', (_MetricsHandler,), {'metrics_state': state})
    server_cls = _IPv6MetricsServer if ':' in host else _IPv4MetricsServer
    httpd = server_cls((host, port), handler)
    thread = threading.Thread(target=httpd.serve_forever, name='metrics-http', daemon=True)
    thread.start()
    return httpd


# ---------------------------------------------------------------------------
# Event loop & CLI entrypoint
# ---------------------------------------------------------------------------


class EventSelector(Protocol):
    """Minimal subset of `selectors.BaseSelector` used by `run_loop`."""

    def register(self, fileobj: int, events: int, data: Any = ...) -> Any: ...
    def unregister(self, fileobj: int) -> Any: ...
    def select(self, timeout: float | None = ...) -> list[tuple[selectors.SelectorKey, int]]: ...
    def close(self) -> None: ...


def run_loop(
    watcher: NetlinkWatcher,
    reconciler: Reconciler,
    *,
    reconcile_interval: float = DEFAULT_RECONCILE_INTERVAL_SECONDS,
    rotation_poll_interval: float = ROTATION_POLL_SECONDS,
    backoff_schedule: Sequence[float] = BACKOFF_SCHEDULE,
    stop_event: threading.Event | None = None,
    wakeup_fd: int | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    selector_factory: Callable[[], EventSelector] = selectors.DefaultSelector,
) -> None:
    """Run initial dump + reconcile, then watch netlink events alongside periodic full reconciles."""
    stopped = stop_event or threading.Event()
    sel = selector_factory()
    netlink_fd = watcher.fileno()
    netlink_registered = False
    if wakeup_fd is not None:
        _ = sel.register(wakeup_fd, selectors.EVENT_READ, data='wakeup')

    backoff_index = 0

    def _schedule_next(outcome: ReconcileOutcome, now: float) -> float:
        nonlocal backoff_index
        if not outcome.ok:
            delay = backoff_schedule[min(backoff_index, len(backoff_schedule) - 1)]
            backoff_index = min(backoff_index + 1, len(backoff_schedule) - 1)
            return now + delay
        backoff_index = 0
        if outcome.rotation_pending:
            return now + rotation_poll_interval
        return now + reconcile_interval

    def _set_netlink_watch(enabled: bool) -> None:
        nonlocal netlink_registered
        if enabled and not netlink_registered:
            _ = sel.register(netlink_fd, selectors.EVENT_READ, data='netlink')
            netlink_registered = True
        elif not enabled and netlink_registered:
            _ = sel.unregister(netlink_fd)
            netlink_registered = False

    try:
        try:
            watcher.refresh_dump()
            outcome = reconciler.reconcile_table(watcher.table)
        except OSError as exc:
            log.error('initial netlink dump failed: %s', exc)
            outcome = reconciler.record_failure()
        else:
            _set_netlink_watch(True)
        next_full = _schedule_next(outcome, monotonic())

        while not stopped.is_set():
            now = monotonic()
            timeout = max(0.0, next_full - now)
            ready = sel.select(timeout=timeout)
            if stopped.is_set():
                break

            netlink_ready = False
            for key, _ in ready:
                if key.data == 'wakeup' and wakeup_fd is not None:
                    with contextlib.suppress(OSError):
                        _ = os.read(wakeup_fd, 64)
                elif key.data == 'netlink':
                    netlink_ready = True

            if stopped.is_set():
                break

            if netlink_ready:
                try:
                    changed = watcher.read_events()
                except OSError as exc:
                    log.error('netlink read failed: %s', exc)
                    outcome = reconciler.record_failure()
                    next_full = _schedule_next(outcome, monotonic())
                    _set_netlink_watch(False)
                    continue
                if changed:
                    outcome = reconciler.reconcile_table(watcher.table)
                    next_full = _schedule_next(outcome, monotonic())
                    continue

            if monotonic() >= next_full:
                try:
                    watcher.refresh_dump()
                    outcome = reconciler.reconcile_table(watcher.table)
                except OSError as exc:
                    log.error('periodic netlink dump failed: %s', exc)
                    outcome = reconciler.record_failure()
                    _set_netlink_watch(False)
                else:
                    _set_netlink_watch(True)
                next_full = _schedule_next(outcome, monotonic())
    finally:
        sel.close()


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Reconcile worker IPv6 LBIPAM pool and home delegated-prefix deny.')
    _ = parser.add_argument('--worker-ipv4', required=True, help='worker node IPv4 address used to identify eth0')
    _ = parser.add_argument('--worker-mac', required=True, help='worker node MAC address for EUI-64 LB GUA selection')
    _ = parser.add_argument(
        '--delegated-prefix-len', type=int, required=True, help='ISP delegated IPv6 prefix length (e.g. 60)'
    )
    _ = parser.add_argument('--cidr-group', required=True, help='CiliumCIDRGroup name for home delegated prefixes')
    _ = parser.add_argument('--pool-v6', required=True, help='CiliumLoadBalancerIPPool name for worker IPv6')
    _ = parser.add_argument('--lb-pool-label', required=True, help='Service label key selecting the worker LB pool')
    _ = parser.add_argument('--lb-pool-value', required=True, help='Service label value selecting the worker LB pool')
    _ = parser.add_argument('--gateway-namespace', required=True, help='Namespace of the home-site Gateway')
    _ = parser.add_argument('--gateway-name', required=True, help='Name of the home-site Gateway')
    _ = parser.add_argument('--listen-host', required=True, help='Host address the /metrics HTTP server binds')
    _ = parser.add_argument('--port', type=int, required=True, help='TCP port the /metrics HTTP server binds')
    _ = parser.add_argument(
        '--reconcile-interval',
        type=float,
        default=DEFAULT_RECONCILE_INTERVAL_SECONDS,
        help='Periodic full reconcile interval in seconds',
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Entrypoint: starts `/metrics` bound to `--listen-host` and runs the netlink reconcile loop until SIGTERM/SIGINT."""
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', stream=sys.stderr)
    cfg = SyncConfig(
        worker_ipv4=cast('str', args.worker_ipv4),
        worker_mac=cast('str', args.worker_mac),
        delegated_prefix_len=cast('int', args.delegated_prefix_len),
        cidr_group=cast('str', args.cidr_group),
        pool_v6=cast('str', args.pool_v6),
        lb_pool_label=cast('str', args.lb_pool_label),
        lb_pool_value=cast('str', args.lb_pool_value),
        gateway_namespace=cast('str', args.gateway_namespace),
        gateway_name=cast('str', args.gateway_name),
    )
    listen_host = cast('str', args.listen_host)
    port = cast('int', args.port)
    reconcile_interval = cast('float', args.reconcile_interval)

    metrics = MetricsState()
    httpd = start_metrics_server(listen_host, port, metrics)
    watcher = NetlinkWatcher()
    reconciler = Reconciler(K8sClient.in_cluster(), cfg, metrics)

    stop_event = threading.Event()
    received_signals: list[int] = []
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_r, False)
    os.set_blocking(wake_w, False)

    def _handle_stop(signum: int, _frame: FrameType | None) -> None:
        received_signals.append(signum)
        stop_event.set()
        with contextlib.suppress(OSError):
            _ = os.write(wake_w, b'x')

    _ = signal.signal(signal.SIGTERM, _handle_stop)
    _ = signal.signal(signal.SIGINT, _handle_stop)

    log.info(
        'starting worker-gua-sync on %s:%d (worker=%s mac=%s /%d cidrGroup=%s pool=%s)',
        listen_host,
        port,
        cfg.worker_ipv4,
        cfg.worker_mac,
        cfg.delegated_prefix_len,
        cfg.cidr_group,
        cfg.pool_v6,
    )
    try:
        run_loop(
            watcher,
            reconciler,
            reconcile_interval=reconcile_interval,
            stop_event=stop_event,
            wakeup_fd=wake_r,
        )
    finally:
        watcher.close()
        httpd.shutdown()
        httpd.server_close()
        os.close(wake_r)
        os.close(wake_w)
    if received_signals:
        log.info('stopped cleanly on signal %d', received_signals[0])
    else:
        log.info('stopped cleanly')
    return 0


if __name__ == '__main__':
    sys.exit(main())
