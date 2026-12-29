"""`worker-gua-sync` reconciler program: netlink parsing, dual projections, fail-closed deny, LBIPAM rotation, SSA wire contract, metrics, and live kernel netlink rehearsal.

Every unit test uses deterministic clocks, synthetic rtnetlink wire frames, and
in-memory Kubernetes API stand-ins (zero wall-clock sleeps). The live kernel
rehearsal exercises the real `NetlinkWatcher` inside an unprivileged Linux user
+ network namespace (`unshare -Urn`) with real `ip addr` lifecycle transitions.
"""

from __future__ import annotations

import ast
import http.client
import http.server
import json
import os
import selectors
import shutil
import socket
import struct
import sys
import threading
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv6Address, IPv6Network
from pathlib import Path
from typing import Any, Literal, cast

import process_sessions
import pytest

from kluster import conventions
from kluster.components.cilium import worker_gua_sync, worker_gua_sync_program

WORKER_IPV4 = str(conventions.HOMELAB_NODE_IPV4)
WORKER_MAC = conventions.HOMELAB_NODE_MAC
DELEGATED_LEN = conventions.DELEGATED_PREFIX_LEN

PREFIX_OLD_64 = IPv6Network('2001:db8:83:1713::/64')
PREFIX_NEW_64 = IPv6Network('2001:db8:84:2003::/64')
PREFIX_OLD_60 = IPv6Network('2001:db8:83:1710::/60')
PREFIX_NEW_60 = IPv6Network('2001:db8:84:2000::/60')
ULA_PREFIX_64 = IPv6Network('fd1a:665f:8bcb:70::/64')

OLD_GUA = conventions.eui64_address(PREFIX_OLD_64, WORKER_MAC)  # 2001:db8:83:1713:5054:ff:fe07:a
NEW_GUA = conventions.eui64_address(PREFIX_NEW_64, WORKER_MAC)  # 2001:db8:84:2003:5054:ff:fe07:a
ULA_ADDR = conventions.eui64_address(ULA_PREFIX_64, WORKER_MAC)
PRIVACY_ADDR = IPv6Address('2001:db8:83:1713::9999')
LINK_LOCAL_ADDR = IPv6Address('fe80::5054:ff:fe07:a')

CIDR_GROUP_PATH = f'/apis/cilium.io/v2/ciliumcidrgroups/{conventions.HOME_DELEGATED_PREFIX_GROUP}'
POOL_V6_PATH = f'/apis/cilium.io/v2/ciliumloadbalancerippools/{conventions.POOL_WORKER_V6}'
WAN_GW_PATH = (
    f'/apis/gateway.networking.k8s.io/v1/namespaces/{conventions.GATEWAY_NAMESPACE}/gateways/{conventions.GATEWAY_WAN}'
)
GW_SVC_PATH = f'/api/v1/namespaces/{conventions.GATEWAY_NAMESPACE}/services/cilium-gateway-{conventions.GATEWAY_WAN}'
SF_SVC_PATH = '/api/v1/namespaces/qbittorrent/services/qbittorrent-peer-internet'


def _config() -> worker_gua_sync_program.SyncConfig:
    return worker_gua_sync_program.SyncConfig(
        worker_ipv4=WORKER_IPV4,
        worker_mac=WORKER_MAC,
        delegated_prefix_len=DELEGATED_LEN,
        cidr_group=conventions.HOME_DELEGATED_PREFIX_GROUP,
        pool_v6=conventions.POOL_WORKER_V6,
        lb_pool_label=conventions.LB_POOL_LABEL,
        lb_pool_value=conventions.POOL_WORKER,
        gateway_namespace=conventions.GATEWAY_NAMESPACE,
        gateway_name=conventions.GATEWAY_WAN,
    )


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
    scope: int = worker_gua_sync_program.RT_SCOPE_UNIVERSE,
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
    body.extend(_pack_rta(worker_gua_sync_program.IFA_ADDRESS, address.packed))
    if local is not None:
        body.extend(_pack_rta(worker_gua_sync_program.IFA_LOCAL, local.packed))
    if ext_flags is not None:
        body.extend(_pack_rta(worker_gua_sync_program.IFA_FLAGS, struct.pack('=I', ext_flags)))
    if preferred_lft is not None:
        body.extend(
            _pack_rta(
                worker_gua_sync_program.IFA_CACHEINFO,
                struct.pack('=IIII', preferred_lft, valid_lft, cstamp, cstamp),
            )
        )
    return _pack_nlmsg(nlmsg_type, bytes(body), seq=seq)


def _event(
    kind: Literal['new', 'del'],
    addr: IPv4Address | IPv6Address,
    *,
    ifindex: int = 2,
    prefixlen: int | None = None,
    flags: int = 0,
    preferred_lft: int | None = 3600,
    cstamp: int = 100,
    scope: int = worker_gua_sync_program.RT_SCOPE_UNIVERSE,
) -> worker_gua_sync_program.AddrEvent:
    family = socket.AF_INET if isinstance(addr, IPv4Address) else socket.AF_INET6
    default_prefix = 24 if isinstance(addr, IPv4Address) else 64
    return worker_gua_sync_program.AddrEvent(
        kind=kind,
        seq=0,
        ifindex=ifindex,
        family=family,
        address=addr,
        prefixlen=default_prefix if prefixlen is None else prefixlen,
        scope=scope,
        flags=flags,
        preferred_lft=preferred_lft,
        cstamp=cstamp,
    )


def _record(
    addr: IPv4Address | IPv6Address,
    *,
    ifindex: int = 2,
    prefixlen: int | None = None,
    flags: int = 0,
    preferred_lft: int | None = 3600,
    cstamp: int = 100,
    scope: int = worker_gua_sync_program.RT_SCOPE_UNIVERSE,
) -> worker_gua_sync_program.AddrRecord:
    family = socket.AF_INET if isinstance(addr, IPv4Address) else socket.AF_INET6
    default_prefix = 24 if isinstance(addr, IPv4Address) else 64
    return worker_gua_sync_program.AddrRecord(
        ifindex=ifindex,
        family=family,
        address=addr,
        prefixlen=default_prefix if prefixlen is None else prefixlen,
        scope=scope,
        flags=flags,
        preferred_lft=preferred_lft,
        cstamp=cstamp,
    )


def _table(
    *records: worker_gua_sync_program.AddrRecord,
    include_worker_v4: bool = True,
    ifindex: int = 2,
) -> worker_gua_sync_program.AddressTable:
    tbl = worker_gua_sync_program.AddressTable()
    all_records = list(records)
    if include_worker_v4:
        all_records.insert(0, _record(IPv4Address(WORKER_IPV4), ifindex=ifindex, prefixlen=24))
    tbl.replace(all_records)
    return tbl


# ---------------------------------------------------------------------------
# In-memory Kubernetes REST API stand-in (`K8sApi`: strictly GET + SSA PATCH)
# ---------------------------------------------------------------------------


def _deep_merge(target: dict[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(target)
    for key, value in patch.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, Mapping):
            merged[key] = _deep_merge(cast('dict[str, Any]', existing), cast('Mapping[str, Any]', value))
        else:
            merged[key] = json.loads(json.dumps(value))
    return merged


@dataclass
class FakeK8sApi:
    """In-memory Kubernetes REST API implementing `K8sApi` (`get` + `ssa_patch`)."""

    objects: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[tuple[Literal['GET', 'PATCH'], str, Any]] = field(default_factory=list)
    fail_on: dict[str, list[Exception]] = field(default_factory=dict)

    def _copy(self, obj: Mapping[str, Any]) -> dict[str, Any]:
        return cast('dict[str, Any]', json.loads(json.dumps(obj)))

    def _maybe_fail(self, method: str, path: str) -> None:
        base = path.split('?', 1)[0]
        for key in (f'{method} {base}', base):
            queue = self.fail_on.get(key)
            if queue:
                raise queue.pop(0)

    def get(self, path: str) -> Mapping[str, Any] | None:
        self.calls.append(('GET', path, None))
        self._maybe_fail('GET', path)
        parsed = urllib.parse.urlsplit(path)
        if parsed.path == '/api/v1/services':
            params = urllib.parse.parse_qs(parsed.query)
            selector = params.get('labelSelector', [''])[0]
            label_key, _, label_val = selector.partition('=')
            items: list[dict[str, Any]] = []
            for obj_path, obj in self.objects.items():
                if not obj_path.startswith('/api/v1/namespaces/') or '/services/' not in obj_path:
                    continue
                labels = cast('dict[str, Any]', obj.get('metadata', {}).get('labels', {}))
                if not selector or labels.get(label_key) == label_val:
                    items.append(self._copy(obj))
            return {'apiVersion': 'v1', 'kind': 'ServiceList', 'items': items}
        obj = self.objects.get(parsed.path)
        return self._copy(obj) if obj is not None else None

    def ssa_patch(self, path: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
        self.calls.append(('PATCH', path, self._copy(body)))
        self._maybe_fail('PATCH', path)
        existing = self.objects.get(path, {})
        merged = _deep_merge(existing, body)
        meta = cast('dict[str, Any]', merged.setdefault('metadata', {}))
        managers = cast('list[dict[str, Any]]', meta.setdefault('managedFields', []))
        if not any(entry.get('manager') == worker_gua_sync_program.FIELD_MANAGER for entry in managers):
            managers.append({'manager': worker_gua_sync_program.FIELD_MANAGER})
        self.objects[path] = merged
        return self._copy(merged)


def _gateway_service(ip_list: list[str]) -> dict[str, Any]:
    return {
        'apiVersion': 'v1',
        'kind': 'Service',
        'metadata': {
            'namespace': conventions.GATEWAY_NAMESPACE,
            'name': f'cilium-gateway-{conventions.GATEWAY_WAN}',
            'labels': {
                conventions.LB_POOL_LABEL: conventions.POOL_WORKER,
                worker_gua_sync_program.GATEWAY_NAME_LABEL: conventions.GATEWAY_WAN,
            },
            'annotations': {},
        },
        'spec': {'type': 'LoadBalancer'},
        'status': {'loadBalancer': {'ingress': [{'ip': ip} for ip in ip_list]}},
    }


def _site_forward_service(
    namespace: str, name: str, *, ingress: list[str], ips_annotation: str | None = None
) -> dict[str, Any]:
    annotations: dict[str, str] = {}
    if ips_annotation is not None:
        annotations[worker_gua_sync_program.LB_IPAM_IPS] = ips_annotation
    return {
        'apiVersion': 'v1',
        'kind': 'Service',
        'metadata': {
            'namespace': namespace,
            'name': name,
            'labels': {conventions.LB_POOL_LABEL: conventions.POOL_WORKER},
            'annotations': annotations,
        },
        'spec': {'type': 'LoadBalancer'},
        'status': {'loadBalancer': {'ingress': [{'ip': ip} for ip in ingress]}},
    }


# ---------------------------------------------------------------------------
# 1. Stdlib-only & EUI-64 parity
# ---------------------------------------------------------------------------


def test_worker_gua_sync_program_imports_standard_library_only() -> None:
    """The mounted script runs under `python -I -B` inside the container with zero third-party or `kluster` imports."""
    source = Path(worker_gua_sync_program.__file__).read_text()
    tree = ast.parse(source, filename=worker_gua_sync_program.__file__)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module.split('.')[0])

    non_stdlib = sorted(imported - set(sys.stdlib_module_names))
    assert non_stdlib == []


def test_eui64_iid_agrees_with_conventions_eui64_address() -> None:
    """The standalone program's modified EUI-64 calculation matches `conventions.eui64_address`."""
    expected = conventions.eui64_address(PREFIX_OLD_64, WORKER_MAC)
    iid = worker_gua_sync_program.eui64_iid(WORKER_MAC)
    assert int(expected) & ((1 << 64) - 1) == iid

    with pytest.raises(ValueError, match='MAC'):
        _ = worker_gua_sync_program.eui64_iid('not-a-mac')


# ---------------------------------------------------------------------------
# 2. Netlink wire parsing & dual projections
# ---------------------------------------------------------------------------


def test_parse_netlink_messages_reads_extended_32bit_flags_and_cacheinfo() -> None:
    """32-bit `IFA_FLAGS` overrides the 8-bit header flags byte, and `IFA_CACHEINFO` surfaces `preferred_lft`."""
    wire = (
        _pack_addr_msg(
            worker_gua_sync_program.RTM_NEWADDR,
            ifindex=2,
            address=OLD_GUA,
            prefixlen=64,
            ifa_flags=0,
            ext_flags=worker_gua_sync_program.IFA_F_DEPRECATED | 0x200,
            preferred_lft=0,
            valid_lft=1800,
            cstamp=555,
            seq=7,
        )
        + _pack_addr_msg(
            worker_gua_sync_program.RTM_DELADDR,
            ifindex=2,
            address=PRIVACY_ADDR,
            prefixlen=64,
            seq=7,
        )
        + _pack_nlmsg(worker_gua_sync_program.NLMSG_DONE, struct.pack('=i', 0), seq=7)
    )
    events = worker_gua_sync_program.parse_netlink_messages(wire)
    assert len(events) == 3

    first = events[0]
    assert isinstance(first, worker_gua_sync_program.AddrEvent)
    assert first.kind == 'new'
    assert first.address == OLD_GUA
    assert first.flags == (worker_gua_sync_program.IFA_F_DEPRECATED | 0x200)
    assert first.preferred_lft == 0
    assert first.cstamp == 555

    second = events[1]
    assert isinstance(second, worker_gua_sync_program.AddrEvent)
    assert second.kind == 'del'
    assert second.address == PRIVACY_ADDR

    assert isinstance(events[2], worker_gua_sync_program.DumpDone)


def test_select_lb_gua_picks_only_preferred_eui64_and_skips_deprecated_even_when_smaller() -> None:
    """`select_lb_gua` ignores deprecated (by flag or `preferred_lft == 0`), tentative, DADFAILED, ULA, and non-EUI-64 addresses."""
    assert OLD_GUA < NEW_GUA

    records = [
        _record(OLD_GUA, flags=worker_gua_sync_program.IFA_F_DEPRECATED, preferred_lft=0),
        _record(NEW_GUA, flags=0, preferred_lft=3600),
        _record(ULA_ADDR, flags=0, preferred_lft=3600),
        _record(PRIVACY_ADDR, flags=0, preferred_lft=3600),
        _record(LINK_LOCAL_ADDR, flags=0, preferred_lft=3600),
    ]
    assert worker_gua_sync_program.select_lb_gua(records, WORKER_MAC) == str(NEW_GUA)

    # Deprecated strictly via `preferred_lft == 0` without IFA_F_DEPRECATED is also excluded.
    assert worker_gua_sync_program.select_lb_gua([_record(OLD_GUA, flags=0, preferred_lft=0)], WORKER_MAC) is None

    # Deprecated strictly via IFA_F_DEPRECATED (even with non-zero or absent preferred_lft) is also excluded.
    assert (
        worker_gua_sync_program.select_lb_gua(
            [
                _record(OLD_GUA, flags=worker_gua_sync_program.IFA_F_DEPRECATED, preferred_lft=3600),
                _record(NEW_GUA, flags=worker_gua_sync_program.IFA_F_DEPRECATED, preferred_lft=None),
            ],
            WORKER_MAC,
        )
        is None
    )

    # Tentative and DADFAILED are excluded.
    assert (
        worker_gua_sync_program.select_lb_gua(
            [
                _record(OLD_GUA, flags=worker_gua_sync_program.IFA_F_TENTATIVE, preferred_lft=3600),
                _record(NEW_GUA, flags=worker_gua_sync_program.IFA_F_DADFAILED, preferred_lft=3600),
            ],
            WORKER_MAC,
        )
        is None
    )


def test_select_home_prefixes_includes_deprecated_tentative_non_eui64_and_enforces_48_floor() -> None:
    """`select_home_prefixes` tracks all live non-ULA global prefixes across overlap, excludes ULA/DADFAILED, and refuses < /48."""
    other_64 = IPv6Network('2001:db8:85:3003::/64')
    tentative_addr = IPv6Address('2001:db8:85:3003::42')
    dadfailed_addr = IPv6Address('2001:db8:86:4003::1')

    tbl = _table(
        _record(OLD_GUA, prefixlen=64, flags=worker_gua_sync_program.IFA_F_DEPRECATED, preferred_lft=0),
        _record(NEW_GUA, prefixlen=64, flags=0, preferred_lft=3600),
        _record(PRIVACY_ADDR, prefixlen=64, flags=0, preferred_lft=3600),  # same /60 as OLD_GUA -> deduplicated
        _record(tentative_addr, prefixlen=64, flags=worker_gua_sync_program.IFA_F_TENTATIVE, preferred_lft=3600),
        _record(dadfailed_addr, prefixlen=64, flags=worker_gua_sync_program.IFA_F_DADFAILED, preferred_lft=3600),
        _record(ULA_ADDR, prefixlen=64, flags=0, preferred_lft=3600),
        _record(LINK_LOCAL_ADDR, prefixlen=64, flags=0, preferred_lft=3600),
    )
    ifindex = tbl.interface_for_ipv4(IPv4Address(WORKER_IPV4))
    assert ifindex == 2
    prefixes = worker_gua_sync_program.select_home_prefixes(tbl.ipv6_for_ifindex(ifindex), DELEGATED_LEN)
    assert prefixes == [
        str(PREFIX_OLD_60),
        str(PREFIX_NEW_60),
        str(IPv6Network(f'{other_64.network_address}/{DELEGATED_LEN}', strict=False)),
    ]

    # Deleting OLD_GUA + PRIVACY_ADDR + tentative leaves only PREFIX_NEW_60.
    for addr in (OLD_GUA, PRIVACY_ADDR, tentative_addr):
        tbl.apply(_event('del', addr))
    assert worker_gua_sync_program.select_home_prefixes(tbl.ipv6_for_ifindex(ifindex), DELEGATED_LEN) == [
        str(PREFIX_NEW_60)
    ]

    # Refuses delegated_prefix_len < 48 and refuses on-link prefixlen < 48.
    with pytest.raises(ValueError, match='48'):
        _ = worker_gua_sync_program.select_home_prefixes(tbl.ipv6_for_ifindex(ifindex), 47)
    with pytest.raises(ValueError, match='/48'):
        _ = worker_gua_sync_program.select_home_prefixes([_record(NEW_GUA, prefixlen=40)], DELEGATED_LEN)

    # Masking takes min(prefixlen, delegated_prefix_len): a /56 on-link address stays /56 when delegated is /60.
    assert worker_gua_sync_program.select_home_prefixes([_record(NEW_GUA, prefixlen=56)], 60) == [
        str(IPv6Network(f'{NEW_GUA}/56', strict=False))
    ]


# ---------------------------------------------------------------------------
# 3. Fail-closed retention & cold boot
# ---------------------------------------------------------------------------


def test_fail_closed_retention_preserves_existing_cidr_group_and_keeps_ipv4_on_zero_gua() -> None:
    """Transient zero-GUA never clears an existing `CiliumCIDRGroup/home-delegated-prefix`, keeps IPv4 bindings, and holds `worker-v6` until target Services drop the old IPv6."""
    api = FakeK8sApi(
        objects={
            WAN_GW_PATH: {
                'metadata': {'namespace': conventions.GATEWAY_NAMESPACE, 'name': conventions.GATEWAY_WAN},
                'spec': {},
            },
            GW_SVC_PATH: _gateway_service([WORKER_IPV4, str(OLD_GUA)]),
            SF_SVC_PATH: _site_forward_service(
                'qbittorrent', 'qbittorrent-peer-internet', ingress=[WORKER_IPV4, str(OLD_GUA)]
            ),
        }
    )

    reconciler = worker_gua_sync_program.Reconciler(api, _config(), worker_gua_sync_program.MetricsState())

    # Populate steady state with OLD_GUA.
    steady = reconciler.reconcile_table(_table(_record(OLD_GUA)))
    assert steady.ok is True
    assert steady.snapshot.home_deny_ready == 1
    assert steady.snapshot.home_deny_stale == 0
    assert steady.snapshot.home_deny_prefix_count == 1
    assert steady.snapshot.lb_ready == 1

    api.calls.clear()

    # Transient zero-GUA while Services still hold OLD_GUA: home-delegated-prefix is retained untouched,
    # bindings drop to IPv4, and worker-v6 holds [OLD_GUA/128] with rotation_pending=True until Services evict OLD_GUA.
    drop = reconciler.reconcile_table(_table())
    assert drop.ok is True
    assert drop.rotation_pending is True
    assert drop.snapshot.home_deny_ready == 0
    assert drop.snapshot.home_deny_stale == 1
    assert drop.snapshot.home_deny_prefix_count == 1
    assert drop.snapshot.lb_ready == 0
    assert drop.snapshot.reconcile_success == 1

    assert [call for call in api.calls if call[0] == 'PATCH' and call[1] == CIDR_GROUP_PATH] == []
    assert api.objects[CIDR_GROUP_PATH]['spec']['externalCIDRs'] == [str(PREFIX_OLD_60)]
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == [{'cidr': f'{OLD_GUA}/128'}]
    assert api.objects[WAN_GW_PATH]['spec']['addresses'] == [{'type': 'IPAddress', 'value': WORKER_IPV4}]
    assert api.objects[SF_SVC_PATH]['metadata']['annotations'][worker_gua_sync_program.LB_IPAM_IPS] == WORKER_IPV4

    # Once every target Service drops OLD_GUA from status.loadBalancer.ingress, worker-v6 shrinks cleanly to [].
    api.objects[GW_SVC_PATH] = _gateway_service([WORKER_IPV4])
    api.objects[SF_SVC_PATH]['status']['loadBalancer']['ingress'] = [{'ip': WORKER_IPV4}]
    drained = reconciler.reconcile_table(_table())
    assert drained.ok is True
    assert drained.rotation_pending is False
    assert drained.snapshot.lb_ready == 0
    assert drained.snapshot.home_deny_stale == 1
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == []


def test_dad_window_holds_worker_v6_until_services_drop_old_ipv6() -> None:
    """During a prefix rotation DAD window (`OLD_GUA` deprecated, `NEW_GUA` tentative), `worker-v6` is never shrunk while any target Service still holds `OLD_GUA`."""
    api = FakeK8sApi(
        objects={
            WAN_GW_PATH: {
                'metadata': {'namespace': conventions.GATEWAY_NAMESPACE, 'name': conventions.GATEWAY_WAN},
                'spec': {},
            },
            GW_SVC_PATH: _gateway_service([WORKER_IPV4, str(OLD_GUA)]),
            SF_SVC_PATH: _site_forward_service(
                'qbittorrent', 'qbittorrent-peer-internet', ingress=[WORKER_IPV4, str(OLD_GUA)]
            ),
        }
    )
    reconciler = worker_gua_sync_program.Reconciler(api, _config(), worker_gua_sync_program.MetricsState())
    steady = reconciler.reconcile_table(_table(_record(OLD_GUA)))
    assert steady.snapshot.lb_ready == 1

    # DAD window: OLD_GUA deprecated, NEW_GUA tentative -> select_lb_gua is None while both prefixes stay denied.
    dad_table = _table(
        _record(OLD_GUA, flags=worker_gua_sync_program.IFA_F_DEPRECATED, preferred_lft=0),
        _record(NEW_GUA, flags=worker_gua_sync_program.IFA_F_TENTATIVE, preferred_lft=3600),
    )
    dad = reconciler.reconcile_table(dad_table)
    assert dad.ok is True
    assert dad.rotation_pending is True
    assert dad.snapshot.lb_ready == 0
    assert dad.snapshot.home_deny_ready == 1
    assert api.objects[CIDR_GROUP_PATH]['spec']['externalCIDRs'] == [str(PREFIX_OLD_60), str(PREFIX_NEW_60)]
    # worker-v6 must still hold OLD_GUA/128 (never blocks: []) while Services still list OLD_GUA.
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == [{'cidr': f'{OLD_GUA}/128'}]
    assert api.objects[WAN_GW_PATH]['spec']['addresses'] == [{'type': 'IPAddress', 'value': WORKER_IPV4}]

    # Partial eviction (Gateway drops OLD_GUA, SiteForward still holds OLD_GUA) still refuses to shrink worker-v6.
    api.objects[GW_SVC_PATH] = _gateway_service([WORKER_IPV4])
    partial = reconciler.reconcile_table(dad_table)
    assert partial.rotation_pending is True
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == [{'cidr': f'{OLD_GUA}/128'}]

    # DAD completes before SiteForward drops OLD_GUA: pool widens to [OLD_GUA/128, NEW_GUA/128] cleanly.
    post_dad = reconciler.reconcile_table(
        _table(
            _record(OLD_GUA, flags=worker_gua_sync_program.IFA_F_DEPRECATED, preferred_lft=0),
            _record(NEW_GUA, flags=0, preferred_lft=3600),
        )
    )
    assert post_dad.ok is True
    assert post_dad.rotation_pending is True
    assert post_dad.snapshot.lb_ready == 0
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == [
        {'cidr': f'{OLD_GUA}/128'},
        {'cidr': f'{NEW_GUA}/128'},
    ]


def test_cold_boot_with_zero_gua_leaves_cidr_group_and_v6_pool_uncreated_while_binding_ipv4() -> None:
    """Cold boot with zero GUAs leaves `home-delegated-prefix` and `worker-v6` absent (`home_deny_stale=0`), while still binding IPv4."""
    api = FakeK8sApi(
        objects={
            WAN_GW_PATH: {
                'metadata': {'namespace': conventions.GATEWAY_NAMESPACE, 'name': conventions.GATEWAY_WAN},
                'spec': {},
            },
            SF_SVC_PATH: _site_forward_service('qbittorrent', 'qbittorrent-peer-internet', ingress=[WORKER_IPV4]),
        }
    )

    reconciler = worker_gua_sync_program.Reconciler(api, _config(), worker_gua_sync_program.MetricsState())
    outcome = reconciler.reconcile_table(_table())

    assert outcome.ok is True
    assert outcome.snapshot == worker_gua_sync_program.MetricsSnapshot(
        lb_ready=0,
        home_deny_ready=0,
        home_deny_stale=0,
        home_deny_prefix_count=0,
        reconcile_success=1,
    )
    assert CIDR_GROUP_PATH not in api.objects
    assert POOL_V6_PATH not in api.objects
    assert api.objects[WAN_GW_PATH]['spec']['addresses'] == [{'type': 'IPAddress', 'value': WORKER_IPV4}]
    assert api.objects[SF_SVC_PATH]['metadata']['annotations'][worker_gua_sync_program.LB_IPAM_IPS] == WORKER_IPV4


# ---------------------------------------------------------------------------
# 4. Isolated Cilium sharingIndex rotation & SSA wire contract
# ---------------------------------------------------------------------------


def test_rotation_widens_patches_bindings_waits_for_status_eviction_and_shrinks() -> None:
    """Rotation widens `worker-v6`, SSA-patches `wan-gw` + `SiteForward` Services (skipping Cilium's generated Gateway Service), waits for `old_gua` eviction, then shrinks."""
    api = FakeK8sApi(
        objects={
            WAN_GW_PATH: {
                'metadata': {'namespace': conventions.GATEWAY_NAMESPACE, 'name': conventions.GATEWAY_WAN},
                'spec': {},
            },
            GW_SVC_PATH: _gateway_service([WORKER_IPV4, str(OLD_GUA)]),
            SF_SVC_PATH: _site_forward_service(
                'qbittorrent',
                'qbittorrent-peer-internet',
                ingress=[WORKER_IPV4, str(OLD_GUA)],
                ips_annotation=f'{WORKER_IPV4},{OLD_GUA}',
            ),
        }
    )

    reconciler = worker_gua_sync_program.Reconciler(api, _config(), worker_gua_sync_program.MetricsState())

    # 1. Steady state on OLD_GUA.
    r1 = reconciler.reconcile_table(_table(_record(OLD_GUA)))
    assert r1.ok is True
    assert r1.rotation_pending is False
    assert r1.snapshot.lb_ready == 1
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == [{'cidr': f'{OLD_GUA}/128'}]
    assert api.objects[CIDR_GROUP_PATH]['spec']['externalCIDRs'] == [str(PREFIX_OLD_60)]

    # 2. Overlap: OLD_GUA deprecated, NEW_GUA preferred; Services still report OLD_GUA in status.
    t_overlap = _table(
        _record(OLD_GUA, flags=worker_gua_sync_program.IFA_F_DEPRECATED, preferred_lft=0),
        _record(NEW_GUA, flags=0, preferred_lft=3600),
    )
    api.calls.clear()
    r2 = reconciler.reconcile_table(t_overlap)

    assert r2.ok is True
    assert r2.rotation_pending is True
    assert r2.snapshot.lb_ready == 0
    assert r2.snapshot.home_deny_ready == 1
    assert r2.snapshot.home_deny_prefix_count == 2
    assert api.objects[CIDR_GROUP_PATH]['spec']['externalCIDRs'] == [str(PREFIX_OLD_60), str(PREFIX_NEW_60)]
    # Pool widened to keep OLD_GUA alongside NEW_GUA until Services drop OLD_GUA.
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == [
        {'cidr': f'{OLD_GUA}/128'},
        {'cidr': f'{NEW_GUA}/128'},
    ]
    # Gateway and SiteForward Service bindings updated to NEW_GUA; Cilium's generated Gateway Service is never patched.
    assert api.objects[WAN_GW_PATH]['spec']['addresses'] == [
        {'type': 'IPAddress', 'value': WORKER_IPV4},
        {'type': 'IPAddress', 'value': str(NEW_GUA)},
    ]
    assert api.objects[SF_SVC_PATH]['metadata']['annotations'][worker_gua_sync_program.LB_IPAM_IPS] == (
        f'{WORKER_IPV4},{NEW_GUA}'
    )
    patched_services = [path for method, path, _ in api.calls if method == 'PATCH' and '/services/' in path]
    assert patched_services == [SF_SVC_PATH]

    # 3. Partial eviction: Gateway Service moved to NEW_GUA, SiteForward still holds OLD_GUA -> stay widened.
    api.objects[GW_SVC_PATH] = _gateway_service([WORKER_IPV4, str(NEW_GUA)])
    r3 = reconciler.reconcile_table(t_overlap)
    assert r3.rotation_pending is True
    assert r3.snapshot.lb_ready == 0
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == [
        {'cidr': f'{OLD_GUA}/128'},
        {'cidr': f'{NEW_GUA}/128'},
    ]

    # 4. Complete eviction: both Services now report NEW_GUA -> step 3 shrinks worker-v6 to [NEW_GUA/128].
    api.objects[SF_SVC_PATH]['status']['loadBalancer']['ingress'] = [{'ip': WORKER_IPV4}, {'ip': str(NEW_GUA)}]
    r4 = reconciler.reconcile_table(t_overlap)
    assert r4.ok is True
    assert r4.rotation_pending is False
    assert r4.snapshot.lb_ready == 1
    assert api.objects[POOL_V6_PATH]['spec']['blocks'] == [{'cidr': f'{NEW_GUA}/128'}]

    # 5. OLD_GUA removed from interface -> CiliumCIDRGroup shrinks to [PREFIX_NEW_60].
    r5 = reconciler.reconcile_table(_table(_record(NEW_GUA)))
    assert r5.ok is True
    assert r5.snapshot.home_deny_prefix_count == 1
    assert api.objects[CIDR_GROUP_PATH]['spec']['externalCIDRs'] == [str(PREFIX_NEW_60)]


def test_lb_ready_requires_non_empty_targets_all_holding_preferred_gua() -> None:
    """`worker_gua_sync_lb_ready` stays `0` (with `rotation_pending=True`) when no worker-pool Services exist, on cold boot before IPv6 assignment, and under partial assignment."""
    api = FakeK8sApi(
        objects={
            WAN_GW_PATH: {
                'metadata': {'namespace': conventions.GATEWAY_NAMESPACE, 'name': conventions.GATEWAY_WAN},
                'spec': {},
            },
        }
    )
    reconciler = worker_gua_sync_program.Reconciler(api, _config(), worker_gua_sync_program.MetricsState())

    # (a) Missing target Services (targets == []): lb_ready must be 0, rotation_pending True.
    empty_targets = reconciler.reconcile_table(_table(_record(NEW_GUA)))
    assert empty_targets.ok is True
    assert empty_targets.rotation_pending is True
    assert empty_targets.snapshot.lb_ready == 0

    # (b) Cold boot: Gateway and SiteForward Services exist with empty / IPv4-only status.loadBalancer.ingress.
    api.objects[GW_SVC_PATH] = _gateway_service([])
    api.objects[SF_SVC_PATH] = _site_forward_service('qbittorrent', 'qbittorrent-peer-internet', ingress=[WORKER_IPV4])
    cold_boot = reconciler.reconcile_table(_table(_record(NEW_GUA)))
    assert cold_boot.ok is True
    assert cold_boot.rotation_pending is True
    assert cold_boot.snapshot.lb_ready == 0

    # (c) Partial assignment: Gateway Service holds NEW_GUA while SiteForward still holds IPv4-only.
    api.objects[GW_SVC_PATH] = _gateway_service([WORKER_IPV4, str(NEW_GUA)])
    partial = reconciler.reconcile_table(_table(_record(NEW_GUA)))
    assert partial.ok is True
    assert partial.rotation_pending is True
    assert partial.snapshot.lb_ready == 0

    # (d) Full convergence: every target Service lists NEW_GUA in status.loadBalancer.ingress -> lb_ready == 1.
    api.objects[SF_SVC_PATH]['status']['loadBalancer']['ingress'] = [{'ip': WORKER_IPV4}, {'ip': str(NEW_GUA)}]
    converged = reconciler.reconcile_table(_table(_record(NEW_GUA)))
    assert converged.ok is True
    assert converged.rotation_pending is False
    assert converged.snapshot.lb_ready == 1


def test_k8s_client_uses_ssa_patch_only_rereads_projected_token_and_redacts_errors(tmp_path: Path) -> None:
    """`K8sClient` strictly sends SSA `PATCH ?fieldManager=worker-gua-sync&force=true`, re-reads the projected token per call, and never leaks the token."""
    token_file = tmp_path / 'token'
    _ = token_file.write_text('first-secret-token\n')

    recorded: list[tuple[str, str, str | None, str | None]] = []
    fail_next = [False]

    class FakeApiServer(http.server.BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get('Content-Length', '0'))
            _ = self.rfile.read(length) if length else b''
            recorded.append(
                (self.command, self.path, self.headers.get('Content-Type'), self.headers.get('Authorization'))
            )
            if fail_next[0]:
                body = json.dumps({'message': 'rejected second-secret-token'}).encode()
                self.send_response(403)
            else:
                body = json.dumps({'apiVersion': 'cilium.io/v2', 'kind': 'CiliumCIDRGroup'}).encode()
                self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            _ = self.wfile.write(body)

        def do_GET(self) -> None:
            self._handle()

        def do_PATCH(self) -> None:
            self._handle()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- BaseHTTPRequestHandler signature
            return

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FakeApiServer)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = worker_gua_sync_program.K8sClient(
            f'http://127.0.0.1:{port}',
            credentials=tmp_path,
        )
        _ = client.ssa_patch(
            CIDR_GROUP_PATH,
            {
                'apiVersion': 'cilium.io/v2',
                'kind': 'CiliumCIDRGroup',
                'metadata': {'name': conventions.HOME_DELEGATED_PREFIX_GROUP},
                'spec': {'externalCIDRs': [str(PREFIX_OLD_60)]},
            },
        )

        # Rotate projected token on disk; next request must read the rotated token.
        _ = token_file.write_text('second-secret-token\n')
        _ = client.get(CIDR_GROUP_PATH)

        # Error response echoing the token must redact it before raising K8sError.
        fail_next[0] = True
        with pytest.raises(worker_gua_sync_program.K8sError) as exc_info:
            _ = client.get(POOL_V6_PATH)

        assert 'second-secret-token' not in str(exc_info.value)
        assert '<redacted>' in str(exc_info.value)

        method0, path0, ctype0, auth0 = recorded[0]
        assert method0 == 'PATCH'
        assert f'fieldManager={worker_gua_sync_program.FIELD_MANAGER}' in path0
        assert 'force=true' in path0
        assert ctype0 == worker_gua_sync_program.SSA_CONTENT_TYPE
        assert auth0 == 'Bearer first-secret-token'

        method1, _, _, auth1 = recorded[1]
        assert method1 == 'GET'
        assert auth1 == 'Bearer second-secret-token'
        assert all(cmd in {'GET', 'PATCH'} for cmd, _, _, _ in recorded)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------------------------------------------------------------------------
# 5. Fault isolation, metrics server, and deterministic run_loop
# ---------------------------------------------------------------------------


def test_fault_isolation_and_metrics_http_exposition() -> None:
    """LB API errors do not abort home-prefix deny reconciliation, and `/metrics` serves every gauge on the bound host."""
    api = FakeK8sApi(fail_on={f'GET {POOL_V6_PATH}': [worker_gua_sync_program.K8sError('simulated apiserver error')]})

    metrics = worker_gua_sync_program.MetricsState()
    reconciler = worker_gua_sync_program.Reconciler(api, _config(), metrics)
    outcome = reconciler.reconcile_table(_table(_record(OLD_GUA)))

    assert outcome.ok is False
    assert outcome.snapshot == worker_gua_sync_program.MetricsSnapshot(
        lb_ready=0,
        home_deny_ready=1,
        home_deny_stale=0,
        home_deny_prefix_count=1,
        reconcile_success=0,
    )
    assert api.objects[CIDR_GROUP_PATH]['spec']['externalCIDRs'] == [str(PREFIX_OLD_60)]

    server = worker_gua_sync_program.start_metrics_server('127.0.0.1', 0, metrics)
    try:
        host, port = server.server_address[:2]
        assert host == '127.0.0.1'

        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        conn.request('GET', '/metrics')
        resp = conn.getresponse()
        body = resp.read().decode()
        assert resp.status == 200
        assert f'{worker_gua_sync.LB_READY} 0' in body
        assert f'{worker_gua_sync.HOME_DENY_READY} 1' in body
        assert f'{worker_gua_sync.HOME_DENY_STALE} 0' in body
        assert f'{worker_gua_sync.HOME_DENY_PREFIX_COUNT} 1' in body
        assert f'{worker_gua_sync.RECONCILE_SUCCESS} 0' in body

        conn.request('GET', '/healthz')
        missing = conn.getresponse()
        _ = missing.read()
        assert missing.status == 404
        conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_run_loop_reacts_to_netlink_events_and_stops_cleanly_without_sleeping() -> None:
    """`run_loop` performs initial dump + reconcile, wakes immediately on netlink readability, and exits on `wakeup_fd`."""
    nl_r, nl_w = os.pipe()
    wake_r, wake_w = os.pipe()
    os.set_blocking(nl_r, False)
    os.set_blocking(wake_r, False)
    stop_event = threading.Event()
    calls: list[str] = []

    class FakeWatcher(worker_gua_sync_program.NetlinkWatcher):
        def __init__(self) -> None:
            self.table = _table(_record(OLD_GUA))

        def fileno(self) -> int:
            return nl_r

        def refresh_dump(self) -> None:
            calls.append('dump')

        def read_events(self) -> bool:
            _ = os.read(nl_r, 64)
            calls.append('event')
            self.table = _table(_record(NEW_GUA))
            stop_event.set()
            _ = os.write(wake_w, b'x')
            return True

        def close(self) -> None:
            return

    api = FakeK8sApi(
        objects={
            WAN_GW_PATH: {
                'metadata': {'namespace': conventions.GATEWAY_NAMESPACE, 'name': conventions.GATEWAY_WAN},
                'spec': {},
            },
            GW_SVC_PATH: _gateway_service([WORKER_IPV4, str(OLD_GUA)]),
        }
    )
    reconciler = worker_gua_sync_program.Reconciler(api, _config(), worker_gua_sync_program.MetricsState())

    try:
        # Pre-arm one netlink event so select wakes immediately without waiting for any timer.
        _ = os.write(nl_w, b'1')
        worker_gua_sync_program.run_loop(
            FakeWatcher(),
            reconciler,
            reconcile_interval=3600.0,
            rotation_poll_interval=3600.0,
            stop_event=stop_event,
            wakeup_fd=wake_r,
            monotonic=lambda: 1000.0,
        )
        assert calls == ['dump', 'event']
        assert api.objects[WAN_GW_PATH]['spec']['addresses'] == [
            {'type': 'IPAddress', 'value': WORKER_IPV4},
            {'type': 'IPAddress', 'value': str(NEW_GUA)},
        ]
    finally:
        for fd in (nl_r, nl_w, wake_r, wake_w):
            os.close(fd)


def test_run_loop_records_failure_and_backs_off_on_netlink_errors() -> None:
    """Netlink `OSError`/`TimeoutError` updates `reconcile_success=0` (preserving readiness gauges), backs off without busy-looping, and recovers cleanly."""
    now = [1000.0]
    stop_event = threading.Event()
    select_timeouts: list[float] = []
    registered_data: set[str] = set()
    read_calls = [0]
    dump_calls = [0]
    snapshots_at_select: list[worker_gua_sync_program.MetricsSnapshot] = []

    api = FakeK8sApi(
        objects={
            WAN_GW_PATH: {
                'metadata': {'namespace': conventions.GATEWAY_NAMESPACE, 'name': conventions.GATEWAY_WAN},
                'spec': {},
            },
            GW_SVC_PATH: _gateway_service([WORKER_IPV4, str(OLD_GUA)]),
        }
    )
    metrics = worker_gua_sync_program.MetricsState()
    reconciler = worker_gua_sync_program.Reconciler(api, _config(), metrics)

    # Scripted outcomes per call:
    # dump 1 (initial): TimeoutError -> reconcile_success=0, wait backoff[0]=2.0
    # dump 2 (retry):   succeeds with OLD_GUA -> reconcile_success=1, lb_ready=1, home_deny_ready=1, wait reconcile_interval=100.0
    # event 1:          OSError(ENOBUFS) on readable netlink -> reconcile_success=0 (preserves lb_ready=1, home_deny_ready=1),
    #                   unregisters netlink so persistently readable fd does NOT spin, wait backoff[0]=2.0
    # dump 3 (retry):   OSError(EIO) -> reconcile_success=0 (preserves lb_ready=1, home_deny_ready=1), wait backoff[1]=5.0
    # dump 4 (retry):   succeeds with OLD_GUA -> reconcile_success=1, re-registers netlink, wait 100.0
    # event 2:          succeeds with NEW_GUA and sets stop_event
    class ScriptedWatcher(worker_gua_sync_program.NetlinkWatcher):
        def __init__(self) -> None:
            self.table = _table(_record(OLD_GUA))

        def fileno(self) -> int:
            return 42

        def refresh_dump(self) -> None:
            dump_calls[0] += 1
            if dump_calls[0] == 1:
                raise TimeoutError('initial netlink dump timed out')
            if dump_calls[0] == 3:
                raise OSError('periodic netlink dump failed')
            self.table = _table(_record(OLD_GUA))

        def read_events(self) -> bool:
            read_calls[0] += 1
            if read_calls[0] == 1:
                raise OSError('netlink socket overflow')
            self.table = _table(_record(NEW_GUA))
            stop_event.set()
            return True

        def close(self) -> None:
            return

    class FakeSelector:
        def __init__(self) -> None:
            self._keys: dict[int, selectors.SelectorKey] = {}

        def register(self, fileobj: int, events: int, data: Any = None) -> selectors.SelectorKey:
            key = selectors.SelectorKey(fileobj, fileobj, events, data)
            self._keys[fileobj] = key
            if isinstance(data, str):
                registered_data.add(data)
            return key

        def unregister(self, fileobj: int) -> selectors.SelectorKey:
            key = self._keys.pop(fileobj)
            if isinstance(key.data, str):
                registered_data.discard(key.data)
            return key

        def select(self, timeout: float | None = None) -> list[tuple[selectors.SelectorKey, int]]:
            wait = 0.0 if timeout is None else timeout
            select_timeouts.append(wait)
            snapshots_at_select.append(metrics.snapshot())
            # When netlink is registered, simulate an immediately readable netlink socket!
            # When unregistered during backoff, simulate advancing the fake clock across the full backoff timeout.
            if 42 in self._keys:
                return [(self._keys[42], selectors.EVENT_READ)]
            now[0] += wait
            return []

        def close(self) -> None:
            self._keys.clear()
            registered_data.clear()

    worker_gua_sync_program.run_loop(
        ScriptedWatcher(),
        reconciler,
        reconcile_interval=100.0,
        rotation_poll_interval=10.0,
        backoff_schedule=(2.0, 5.0),
        stop_event=stop_event,
        monotonic=lambda: now[0],
        selector_factory=FakeSelector,
    )

    assert dump_calls[0] == 4
    assert read_calls[0] == 2
    assert select_timeouts == [2.0, 100.0, 2.0, 5.0, 100.0]

    # Select 0 (after initial dump TimeoutError): reconcile_success=0, initial zeros preserved.
    assert snapshots_at_select[0] == worker_gua_sync_program.MetricsSnapshot(
        lb_ready=0, home_deny_ready=0, home_deny_stale=0, home_deny_prefix_count=0, reconcile_success=0
    )
    # Select 1 (after dump 2 succeeded): healthy gauges.
    assert snapshots_at_select[1] == worker_gua_sync_program.MetricsSnapshot(
        lb_ready=1, home_deny_ready=1, home_deny_stale=0, home_deny_prefix_count=1, reconcile_success=1
    )
    # Select 2 (after read_events OSError): reconcile_success flipped to 0 while prior readiness gauges stayed 1;
    # netlink was unregistered so it slept the full backoff[0]=2.0 instead of spinning on the readable fd.
    assert snapshots_at_select[2] == worker_gua_sync_program.MetricsSnapshot(
        lb_ready=1, home_deny_ready=1, home_deny_stale=0, home_deny_prefix_count=1, reconcile_success=0
    )
    # Select 3 (after dump 3 OSError): reconcile_success still 0, readiness preserved, backed off to backoff[1]=5.0.
    assert snapshots_at_select[3] == worker_gua_sync_program.MetricsSnapshot(
        lb_ready=1, home_deny_ready=1, home_deny_stale=0, home_deny_prefix_count=1, reconcile_success=0
    )
    # Select 4 (after dump 4 recovered): reconcile_success back to 1 and netlink re-registered for event 2.
    assert snapshots_at_select[4] == worker_gua_sync_program.MetricsSnapshot(
        lb_ready=1, home_deny_ready=1, home_deny_stale=0, home_deny_prefix_count=1, reconcile_success=1
    )
    assert api.objects[WAN_GW_PATH]['spec']['addresses'] == [
        {'type': 'IPAddress', 'value': WORKER_IPV4},
        {'type': 'IPAddress', 'value': str(NEW_GUA)},
    ]


# ---------------------------------------------------------------------------
# 6. Live kernel netlink rehearsal inside an isolated user + network namespace
# ---------------------------------------------------------------------------


_NETNS_PROBE = """
import ipaddress
import json
import subprocess
import sys

sys.path.insert(0, sys.argv[1])
import worker_gua_sync_program as prog

WORKER_IPV4 = ipaddress.IPv4Address(sys.argv[2])
WORKER_MAC = sys.argv[3]
OLD_GUA = sys.argv[4]
NEW_GUA = sys.argv[5]
ULA_ADDR = sys.argv[6]
PRIVACY_ADDR = sys.argv[7]
DELEGATED_LEN = int(sys.argv[8])

def run(*cmd: str) -> None:
    subprocess.run(cmd, check=True)

def snapshot(watcher: prog.NetlinkWatcher) -> dict[str, object]:
    watcher.refresh_dump()
    ifindex = watcher.table.interface_for_ipv4(WORKER_IPV4)
    records = watcher.table.ipv6_for_ifindex(ifindex) if ifindex is not None else []
    lb = prog.select_lb_gua(records, WORKER_MAC)
    deny = prog.select_home_prefixes(records, DELEGATED_LEN)
    return {
        "ifindex": ifindex,
        "lb_gua": lb,
        "home_prefixes": deny,
    }

run("ip", "link", "add", "eth0", "address", WORKER_MAC, "type", "dummy")
run("ip", "link", "set", "eth0", "up")
run("ip", "-4", "addr", "add", f"{WORKER_IPV4}/24", "dev", "eth0")

watcher = prog.NetlinkWatcher()
try:
    results: dict[str, object] = {}
    results["cold_boot"] = snapshot(watcher)

    run("ip", "-6", "addr", "add", f"{ULA_ADDR}/64", "dev", "eth0", "nodad")
    run("ip", "-6", "addr", "add", f"{OLD_GUA}/64", "dev", "eth0", "nodad", "preferred_lft", "3600", "valid_lft", "7200")
    assert watcher.read_events() is True
    results["steady_old"] = snapshot(watcher)

    run("ip", "-6", "addr", "change", f"{OLD_GUA}/64", "dev", "eth0", "preferred_lft", "0", "valid_lft", "1800")
    run("ip", "-6", "addr", "add", f"{PRIVACY_ADDR}/64", "dev", "eth0", "nodad", "preferred_lft", "3600", "valid_lft", "7200")
    run("ip", "-6", "addr", "add", f"{NEW_GUA}/64", "dev", "eth0", "nodad", "preferred_lft", "3600", "valid_lft", "7200")
    assert watcher.read_events() is True
    results["overlap"] = snapshot(watcher)

    run("ip", "-6", "addr", "del", f"{OLD_GUA}/64", "dev", "eth0")
    run("ip", "-6", "addr", "del", f"{PRIVACY_ADDR}/64", "dev", "eth0")
    assert watcher.read_events() is True
    results["post_overlap"] = snapshot(watcher)

    run("ip", "-6", "addr", "del", f"{NEW_GUA}/64", "dev", "eth0")
    assert watcher.read_events() is True
    results["zero_gua"] = snapshot(watcher)

    print(json.dumps(results))
finally:
    watcher.close()
"""


def test_live_kernel_netlink_lifecycle_in_unprivileged_netns() -> None:
    """Real Linux `AF_NETLINK` `RTM_GETADDR` / `RTM_NEWADDR` / `RTM_DELADDR` lifecycle in `unshare -Urn`."""
    if shutil.which('unshare') is None or shutil.which('ip') is None:
        pytest.skip('unshare or ip binary not available')
    probe = process_sessions.run(['unshare', '-Urn', 'true'], text=True, timeout=10)
    if probe.returncode != 0:
        pytest.skip(f'unshare -Urn unavailable: {probe.stderr.strip()}')

    prog_dir = str(Path(worker_gua_sync_program.__file__).resolve().parent)
    result = process_sessions.run(
        [
            'unshare',
            '-Urn',
            sys.executable,
            '-c',
            _NETNS_PROBE,
            prog_dir,
            WORKER_IPV4,
            WORKER_MAC,
            str(OLD_GUA),
            str(NEW_GUA),
            str(ULA_ADDR),
            str(PRIVACY_ADDR),
            str(DELEGATED_LEN),
        ],
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, f'stdout={result.stdout}\nstderr={result.stderr}'
    parsed = cast('dict[str, dict[str, object]]', json.loads(result.stdout))

    for stage in parsed.values():
        assert isinstance(stage['ifindex'], int)
    assert parsed['cold_boot']['lb_gua'] is None
    assert parsed['cold_boot']['home_prefixes'] == []
    assert parsed['steady_old']['lb_gua'] == str(OLD_GUA)
    assert parsed['steady_old']['home_prefixes'] == [str(PREFIX_OLD_60)]
    assert parsed['overlap']['lb_gua'] == str(NEW_GUA)
    assert parsed['overlap']['home_prefixes'] == [str(PREFIX_OLD_60), str(PREFIX_NEW_60)]
    assert parsed['post_overlap']['lb_gua'] == str(NEW_GUA)
    assert parsed['post_overlap']['home_prefixes'] == [str(PREFIX_NEW_60)]
    assert parsed['zero_gua']['lb_gua'] is None
    assert parsed['zero_gua']['home_prefixes'] == []
