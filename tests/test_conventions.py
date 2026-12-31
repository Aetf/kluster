"""The censuses' invariants, their derivations, and the seams that can catch them.

Every census's invariants and seam tests are here, whatever program reads the
census (style/pulumi.md). No case restates a census: a literal copied from a
value typed at its own declaration can only ever fail for whoever edits that
declaration, and goes green again the moment the copy is moved to match
(style/testing.md).

An **invariant** is a relation between the *entries* of a table -- a node that
exists, a node holding one volume, an address inside the subnet it belongs to. A
dataclass makes a pair that must agree impossible to write apart inside one
row; across rows nothing can. They are checked here because the tables are
static code: nothing can break one at runtime that this suite did not already
catch.

A **derivation** is checked against literals, because a rule that computes a
value can be rewritten with no new value typed anywhere: `KNOWN_PREFIXES` holds
the /64s the site's addressing rule has to keep producing.

A **seam** is a reader the census is not the source of -- a workflow file no
import reaches, another program's own spelling of the same decision. Those can
disagree with the census, which is what makes them able to catch it.
"""

from __future__ import annotations

import ast
import base64
import dataclasses
import datetime as dt
import ipaddress
import json
import re
import shutil
import sys
import tokenize
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping
from ipaddress import IPv6Network
from pathlib import Path
from typing import Any, NamedTuple, cast
from urllib.parse import parse_qs, urlsplit

import apps_program
import invented_hosts
import process_sessions
import pytest
import yaml
from credentials_command_tree import tree
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from gateway_services import caddy, served
from renovate_config import Json5Object, pins_off, renovate_config
from workflow_files import (
    GITHUB,
    github_name,
    mapping,
    read_workflow,
    workflow_jobs,
    workflow_on,
    workflow_triggers,
    workflows_and_actions,
)

import kluster.components.gateway.container as container
import kluster.conventions.backup as backup  # noqa: TID251 -- the census reads the module's namespace, not a name it declares
from kluster import conventions
from kluster.components.apps.exposure import published_once
from kluster.components.dns import base as dns_base
from kluster.components.dns import legacy as dns_legacy
from kluster.components.dns import record as dns_record
from kluster.components.dns.record import Block, zone_records
from kluster.components.dns.rewrites import gateway_rewrites, host_rewrites, legacy_vhost_rewrites
from kluster.lib import k8s as lib_k8s
from kluster.scripts import noop_automerge
from kluster.scripts.credentials import cli, slots

# --------------------------------------------------------------------------
# The site, zone, gateway and cloud censuses.
# --------------------------------------------------------------------------

#: The site's /64s as they were written out by hand before the addressing rule
#: derived them. A derivation that stopped matching these would silently
#: renumber the site's firewall rules and resolver rewrites.
KNOWN_PREFIXES = {
    'server': IPv6Network('fd1a:665f:8bcb:80::/64'),
    'iot': IPv6Network('fd1a:665f:8bcb:90::/64'),
    'container': IPv6Network('fd1a:665f:8bcb:5::/64'),
    'cluster': IPv6Network('fd1a:665f:8bcb:70::/64'),
}


def test_a_networks_v6_prefix_is_numbered_after_the_third_octet_of_its_v4() -> None:
    """The site's addressing rule, applied rather than restated.

    Each /64 carries the third octet of its IPv4 subnet as the digits of its
    last group. Deriving it is what makes "a v4 subnet moved and its v6 left
    behind" — rules that match half a network — impossible to declare.
    """
    # Both directions. Iterating the census and indexing the table only ever
    # visits the networks the census still has, so *adding* one fails loudly on
    # a missing key while *deleting* one is simply never reached -- the site
    # loses a network and nothing anywhere notices.
    assert {network.name for network in conventions.SITE_NETWORKS} == set(KNOWN_PREFIXES)

    for network in conventions.SITE_NETWORKS:
        assert network.v6 == KNOWN_PREFIXES[network.name]
        assert network.v6.subnet_of(conventions.SITE_ULA)


def test_the_lan_pool_is_numbered_by_the_same_rule_as_the_networks() -> None:
    """The pool is not a network the gateway serves, but it is at the site.

    Its /64 follows the cluster VLAN's the way its IPv4 subnet follows that
    VLAN's, so the two read as neighbors without ever being one network.
    """
    assert conventions.LAN_POOL.v6 == IPv6Network('fd1a:665f:8bcb:71::/64')
    assert conventions.LAN_POOL.v6.subnet_of(conventions.SITE_ULA)


def test_every_fixed_vip_is_an_address_out_of_the_pool_that_holds_it() -> None:
    """A VIP outside its pool is an address the load balancer can never hand out."""
    for vip in (conventions.LAN_POOL.default_vip, conventions.LAN_POOL.media_vip):
        assert vip.v4 in conventions.LAN_POOL.v4
        assert vip.v6 in conventions.LAN_POOL.v6


def test_a_fixed_vips_two_families_carry_the_same_host_number() -> None:
    """`.1` and `::1` are one address wearing two families.

    The v6 half is written out in full, prefix included, where the pool's own
    /64 is derived — so this is the one place the hand-spelled prefix and the
    host number it carries can drift from the v4 sibling they are meant to
    name. A rewrite pointing at `::2` for what the firewall admits at `.1` is
    a split-horizon answer that reaches the wrong service.
    """
    for vip in (conventions.LAN_POOL.default_vip, conventions.LAN_POOL.media_vip):
        v4_host = int(vip.v4) - int(conventions.LAN_POOL.v4.network_address)
        v6_host = int(vip.v6) - int(conventions.LAN_POOL.v6.network_address)
        assert v4_host == v6_host


@pytest.mark.parametrize(
    ('mac', 'link_local'),
    [
        # RFC 4291 Appendix A's own example, a universally administered MAC:
        # `34-56-78-9A-BC-DE` gives the identifier `36-56-78-FF-FE-9A-BC-DE`.
        pytest.param('34:56:78:9a:bc:de', 'fe80::3656:78ff:fe9a:bcde', id='universal'),
        # QEMU's default guest MAC and the address Linux forms for it, a locally
        # administered one: the bit is set, so inverting clears it, where
        # setting it would leave `52`.
        pytest.param('52:54:00:12:34:56', 'fe80::5054:ff:fe12:3456', id='local'),
    ],
)
def test_a_link_local_address_is_the_modified_eui64_of_the_mac(mac: str, link_local: str) -> None:
    """The universal/local bit inverted and `ff:fe` in the middle, under `fe80::/64`.

    That is the address the kernel forms on the link, which the gateway routes
    through, so a derivation that drifted from it would route to an address
    nothing holds. One MAC of each administration, because on a MAC whose bit
    is clear, inverting it and setting it agree.
    """
    assert conventions.eui64_link_local(mac) == ipaddress.IPv6Address(link_local)


@pytest.mark.parametrize('mac', ['34:56:78:9a:bc', '34:56:78:9a:bc:de:f0', 'not a mac'])
def test_what_is_not_a_mac_forms_no_link_local_address(mac: str) -> None:
    with pytest.raises(ValueError, match='MAC'):
        _ = conventions.eui64_link_local(mac)


@pytest.mark.parametrize(
    ('network', 'mac', 'address'),
    [
        # RFC 4291 Appendix A's identifier, under the documentation prefix
        # (RFC 3849).
        pytest.param('2001:db8:0:1::/64', '34:56:78:9a:bc:de', '2001:db8:0:1:3656:78ff:fe9a:bcde', id='universal'),
        # The identifier Linux forms for QEMU's default guest MAC, which its
        # link-local carries above, under one of the site's own /64s.
        pytest.param('fd1a:665f:8bcb:90::/64', '52:54:00:12:34:56', 'fd1a:665f:8bcb:90:5054:ff:fe12:3456', id='local'),
    ],
)
def test_an_autoconfigured_address_is_the_prefix_and_the_macs_modified_eui64(
    network: str, mac: str, address: str
) -> None:
    """Stateless autoconfiguration puts the link-local's identifier under the advertised /64 (RFC 4862 §5.5.3).

    So a host whose interface forms EUI-64 addresses holds this one on its
    network, and a firewall rule naming the derived address names the
    address the host's connections leave from.
    """
    assert conventions.eui64_address(IPv6Network(network), mac) == ipaddress.IPv6Address(address)


def test_an_identifier_completes_only_a_64() -> None:
    """A wider prefix leaves bits the identifier does not fill, and a narrower one has no room for it."""
    for prefix in ('fd1a:665f:8bcb::/48', 'fd1a:665f:8bcb:90::/80'):
        with pytest.raises(ValueError):
            _ = conventions.eui64_address(IPv6Network(prefix), '52:54:00:12:34:56')


@pytest.mark.parametrize(
    ('prefix', 'subnet_id', 'subnet'),
    [
        # The site's delegation, rewritten under the documentation prefix: a
        # /60, whose ids are the hex digit after its last full hextet.
        pytest.param('2001:db8:83:1710::/60', 7, '2001:db8:83:1717::/64', id='inside-a-60'),
        pytest.param('2001:db8:83:1710::/60', 0xF, '2001:db8:83:171f::/64', id='the-last-of-a-60'),
        # A /48 numbers the whole fourth hextet.
        pytest.param('2001:db8:83::/48', 0x1A2B, '2001:db8:83:1a2b::/64', id='inside-a-48'),
        pytest.param('2001:db8:83:1717::/64', 0, '2001:db8:83:1717::/64', id='a-64-holds-itself'),
    ],
)
def test_a_delegated_subnet_is_the_prefix_with_the_id_in_the_bits_above_the_64(
    prefix: str, subnet_id: int, subnet: str
) -> None:
    """The id is the network's place under the prefix, and `subnet_id` reads it back off the /64."""
    derived = conventions.delegated_subnet(IPv6Network(prefix), subnet_id)

    assert derived == IPv6Network(subnet)
    assert conventions.subnet_id(IPv6Network(prefix), derived) == subnet_id


@pytest.mark.parametrize(
    ('prefix', 'subnet_id'),
    [
        pytest.param('2001:db8:83:1710::/60', 0x10, id='one-past-a-60'),
        pytest.param('2001:db8:83:1710::/62', 7, id='past-a-62'),
        pytest.param('2001:db8:83:1710::/60', -1, id='negative'),
        pytest.param('2001:db8:83:1717::/80', 0, id='a-prefix-longer-than-a-64'),
    ],
)
def test_an_id_the_prefix_cannot_hold_is_refused_rather_than_wrapped(prefix: str, subnet_id: int) -> None:
    """An id past the prefix's room would land in a /64 outside it, or in another network's, so it is refused."""
    with pytest.raises(ValueError, match=r'fit|longer'):
        _ = conventions.delegated_subnet(IPv6Network(prefix), subnet_id)


@pytest.mark.parametrize(
    'subnet',
    [
        pytest.param('2001:db8:83:1727::/64', id='outside'),
        pytest.param('2001:db8:83:1717::/80', id='not-a-64'),
    ],
)
def test_the_id_of_a_subnet_outside_the_prefix_is_refused(subnet: str) -> None:
    with pytest.raises(ValueError, match='is not a /64 under'):
        _ = conventions.subnet_id(IPv6Network('2001:db8:83:1710::/60'), IPv6Network(subnet))


def test_the_delegated_prefix_length_can_number_every_site_network() -> None:
    """The ISP delegation length fits a distinct /64 for every network the site census declares."""
    prefix = IPv6Network(f'2001:db8:83:1710::/{conventions.DELEGATED_PREFIX_LEN}', strict=False)
    subnets = {conventions.delegated_subnet(prefix, index) for index in range(len(conventions.SITE_NETWORKS))}
    assert len(subnets) == len(conventions.SITE_NETWORKS)
    assert all(subnet.subnet_of(prefix) for subnet in subnets)


def test_no_two_site_networks_share_a_vlan() -> None:
    """Two networks on one tag would be one broadcast domain on every port that carries it."""
    tags = [network.vlan_id for network in conventions.SITE_NETWORKS]
    assert len(tags) == len(set(tags)), tags


def test_a_site_hosts_ula_is_the_one_its_interface_forms_from_its_mac() -> None:
    """The ULA is derived from the network and the MAC, so the two cannot be declared apart."""
    host = conventions.SiteHost(
        network=conventions.IOT_VLAN, v4=ipaddress.IPv4Address('192.168.90.200'), mac='52:54:00:12:34:56'
    )
    assert isinstance(host, conventions.SiteDevice)
    assert host.v6 == ipaddress.IPv6Address('fd1a:665f:8bcb:90:5054:ff:fe12:3456')


def test_a_site_device_carries_no_ula_and_refuses_off_network_or_malformed_mac() -> None:
    """`SiteDevice` withholds `.v6` for stable-privacy interfaces while still enforcing network and MAC checks."""
    device = conventions.SiteDevice(
        network=conventions.SERVER_LAN, v4=ipaddress.IPv4Address('192.168.80.200'), mac='02:00:5e:00:00:10'
    )
    assert not hasattr(device, 'v6')
    with pytest.raises(ValueError):
        _ = conventions.SiteDevice(
            network=conventions.IOT_VLAN, v4=ipaddress.IPv4Address('192.168.80.200'), mac='02:00:5e:00:00:10'
        )
    with pytest.raises(ValueError):
        _ = conventions.SiteDevice(
            network=conventions.IOT_VLAN, v4=ipaddress.IPv4Address('192.168.90.200'), mac='02:00:5e:00:00'
        )


@pytest.mark.parametrize(
    ('v4', 'mac'),
    [
        pytest.param('192.168.80.200', '52:54:00:12:34:56', id='off-network'),
        pytest.param('192.168.90.200', '52:54:00:12:34', id='not-a-mac'),
    ],
)
def test_a_site_host_off_its_network_or_without_a_mac_is_refused_where_it_is_declared(v4: str, mac: str) -> None:
    """A malformed MAC is refused at the declaration, not at the first rule that reads the ULA."""
    with pytest.raises(ValueError):
        _ = conventions.SiteHost(network=conventions.IOT_VLAN, v4=ipaddress.IPv4Address(v4), mac=mac)


# The gateway census is held against the artifacts that can disagree with it,
# and restated nowhere. `test_device_services` checks the units and files
# rendered from it.
#
# What no artifact reaches -- a service's address, the build it runs, a vhost's
# label -- is not restated here either. Each is
# typed at its own declaration, so a copy would fail for nobody but the person
# editing it, and what it is coupled to is stated on the row instead.
# `BridgedService.address` states that the LAN's leases already point at it;
# `artifact` names the build as its registry repository names it, which is what
# refuses a pin published somewhere else; `LegacyVhost` states which change
# deletes a row; `BridgedService.vhost` states what the name is for -- a
# public-zone name public resolvers do not answer, reached by the split-horizon
# rewrite (dns.md §4) -- and not what changing one costs the clients already
# using it, which is the constraint that belongs on that row.


def test_every_bridged_service_sits_on_the_container_vlan() -> None:
    """The unit places a service by injecting this address with the VLAN's prefix.

    An address outside the subnet would be configured onto the interface and
    reach nothing, and the resolvers are what every lease on the LAN points at.
    """
    for service in conventions.gateway.SERVICES:
        if isinstance(service, conventions.gateway.BridgedService):
            assert service.address in conventions.CONTAINER_VLAN.v4


def test_every_name_the_gateway_serves_is_one_label_under_the_primary_zone() -> None:
    """The gateway holds one wildcard certificate, and a wildcard covers one label.

    So a vhost deeper than that — or in another zone — is a name its own
    Caddyfile would serve from no site block at all (rfc-002 §9.3). The census
    is where such a name would be introduced, which is where the rule belongs.

    Held symbolically, against `ZONE_PRIMARY` rather than the domain it is:
    every row today builds its name by joining a label to that constant, so a
    deliberate rename of the zone moves the rows with it and this stays green,
    while a row that spells its own name out -- which the field's type admits
    -- is a name in some other zone and reddens it.
    """
    served = [conventions.gateway.VHOST_CONTROLLER]
    served += [service.vhost for service in conventions.gateway.RESOLVERS if service.vhost is not None]

    for vhost in served:
        assert vhost.partition('.')[2] == conventions.ZONE_PRIMARY, vhost


def test_every_legacy_name_is_one_label_under_the_retiring_zone() -> None:
    """The same wildcard rule, held for the census that empties instead of growing.

    A legacy row deeper than one label is a name no site block in the rendered
    file covers, and one under some other zone is a name the proxy holds no
    certificate for at all.

    `LegacyVhost.host` is the label joined to `ZONE_LEGACY`, so what this can
    catch is a label carrying a dot, and a zone rename moves the rows with it.
    """
    hosts = [vhost.host for vhost in conventions.gateway.LEGACY_VHOSTS]

    assert len(set(hosts)) == len(conventions.gateway.LEGACY_VHOSTS)
    for host in hosts:
        assert host.partition('.')[2] == conventions.gateway.ZONE_LEGACY, host


def test_every_name_the_rendered_caddyfile_serves_is_answered_at_the_proxy() -> None:
    """A name the proxy serves resolves on the LAN only where a resolver's rule answers it with the proxy's address.

    None of these names has a public record (dns.md §4), so the rule list both
    resolvers answer from is the only thing that makes them reach the proxy.
    Held from the rendered file, whose site blocks and bare-name redirects are
    the side the rule list is not the source of, against what the gateway's,
    legacy and declared-host derivations answer with: a derivation that dropped
    one of the proxy's names leaves a vhost no client can reach. For the
    gateway's bare name, the proxy's address is first so a browser hits the
    redirect before SSH falls through to the device's leg. What the proxy
    serves at its own address is no name, and takes no answer.
    """
    rendered = container.caddyfile(caddy())
    proxy = conventions.gateway.CADDY
    hosts = {*served(rendered), *re.findall(r'^http://(\S+) \{$', rendered, re.MULTILINE)} - {str(proxy.address)}
    answered: dict[str, list[object]] = {}
    for rewrite in (
        *gateway_rewrites(conventions.gateway.VHOST_CONTROLLER, conventions.gateway.RESOLVERS, proxy),
        *legacy_vhost_rewrites(conventions.gateway.LEGACY_VHOSTS, proxy),
        *host_rewrites(conventions.hosts.validated(), overlay_subnet=conventions.overlay.SUBNET),
    ):
        answered.setdefault(rewrite.domain, []).append(rewrite.answer)

    assert conventions.gateway.VHOST_CONTROLLER in hosts, 'the render serves no controller; the pattern is what broke'
    bare_name = conventions.gateway.CONTROLLER_BARE_NAME
    assert bare_name in hosts
    assert answered[bare_name][0] == proxy.address
    for host in hosts - {bare_name}:
        assert answered.get(host) == [proxy.address], host


def test_two_services_that_run_one_build_have_a_pin_each() -> None:
    """One image can serve two services, and each still gets a pin of its own.

    The resolvers are today's instance: one `adguard` build behind both, and two
    `versions:image-` keys, which is what lets a new build be proven on one
    instance before the other (`conventions.gateway.image_pin`; the namespace
    those keys live in is framework/pulumi.md §3.2).
    """
    pins = [conventions.gateway.image_pin(service) for service in conventions.gateway.SERVICES]
    assert len(set(pins)) == len(conventions.gateway.SERVICES)

    caddy = conventions.gateway.CADDY
    twin = dataclasses.replace(caddy, name='a-second-instance')
    assert conventions.gateway.image_pin(twin) != conventions.gateway.image_pin(caddy)


def test_every_volume_is_attached_to_a_node_the_fleet_declares() -> None:
    """A volume attached to a node that does not exist is an apply that half works."""
    assert conventions.NODE_VOLUMES
    for name, volume in conventions.NODE_VOLUMES.items():
        assert volume.attached_node in conventions.CLOUD_NODES, name


#: What a node volume's name has to be, because it is two things with rules of
#: their own. Talos takes a user volume's name as letters, digits and hyphens,
#: at most as long as a partition label (36) less the `u-` Talos puts before
#: it; a Kubernetes label value, which the name is on the node carrying the
#: volume, has to begin and end with a letter or a digit.
VOLUME_NAME = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,32}[A-Za-z0-9])?')


def test_every_volume_is_named_as_talos_and_a_node_label_accept() -> None:
    """A name Talos refuses is a machine configuration the node rejects at boot."""
    assert conventions.NODE_VOLUMES
    for name in conventions.NODE_VOLUMES:
        assert VOLUME_NAME.fullmatch(name), name


def test_no_volume_takes_the_boot_volumes_name() -> None:
    """`physical` exports each node's boot volume and its rows under their names in one map.

    A row under the boot volume's name would put one OCID over the other there
    (`conventions.PHYSICAL_OUTPUTS.volume_ids`), and the series named from the map
    would call a block volume the boot volume, or the reverse.
    """
    assert conventions.NODE_VOLUMES
    assert conventions.BOOT_VOLUME not in conventions.NODE_VOLUMES


def test_a_volume_is_mounted_under_its_own_name() -> None:
    """The derivation, against a literal: the path is Talos' root joined with the name."""
    assert conventions.node_volume_mount('example') == '/var/mnt/example'


@pytest.mark.parametrize('directory', ['', '.', '/data', '..', 'data/../..', 'data/'])
def test_a_volumes_dataset_lies_in_a_directory_inside_the_mount(directory: str) -> None:
    """At the root the kubelet would walk every file at each boot, and a path that leaves the mount is another disk's."""
    with pytest.raises(ValueError, match='inside its mount'):
        _ = conventions.NodeVolumeEntry(node='cp3', size_gb=1, directory=directory)


def test_no_node_carries_two_volumes() -> None:
    """Checked after the sentinel resolves, which is where two rows can collide.

    Volumes are spread one per node so that the machine configuration's disk
    selection stays "the disk that is not the boot disk" and one node's loss
    takes one preserved dataset rather than two. A following volume landing on
    a node another volume already holds is exactly the state the table can
    reach by an edit somewhere else — `DEDICATED_VIP_NODE`.
    """
    assert conventions.NODE_VOLUMES
    nodes = [volume.attached_node for volume in conventions.NODE_VOLUMES.values()]
    assert sorted(nodes) == sorted(set(nodes))


def test_the_following_volume_is_wherever_the_dedicated_vip_is() -> None:
    """The workload's traffic must leave by the address it arrives on.

    So the volume's node is not a name that could be edited out of step with
    the VIP: it is the sentinel, and it resolves to whatever
    `DEDICATED_VIP_NODE` says today.

    Held against `DEDICATED_VIP_NODE` rather than against the node it names
    today: what this case is about is the *resolution*, and a row that named a
    node directly instead of stating the sentinel would resolve to that node
    and redden here. A literal would add nothing to that and would take a
    deliberate move of the VIP -- an edit typed at `DEDICATED_VIP_NODE`, under
    its own documentation -- and charge it a second edit here as well.
    """
    hath = conventions.NODE_VOLUMES['hath-cache']

    assert hath.node is conventions.FOLLOWS_DEDICATED_VIP
    assert hath.attached_node == conventions.DEDICATED_VIP_NODE
    assert conventions.NodeVolumeEntry(node='cp3', size_gb=1, directory='data').attached_node == 'cp3'


def test_the_block_quota_admits_the_largest_volume_and_a_restore_beside_it() -> None:
    """The quota refuses at creation, so a table that outgrew it never applies.

    The guardrail is a literal of its own on purpose — an envelope this program
    is held to rather than a number derived from what it happens to declare —
    which is exactly why the two have to be compared somewhere. A volume added
    to the table without the envelope following it would not be caught by a
    preview: the refusal arrives from the tenancy, mid-apply, against this
    program's own policy.
    """
    from kluster.components.cloud.guardrails import BLOCK_STORAGE_GB_PER_AD

    largest = max(volume.size_gb for volume in conventions.NODE_VOLUMES.values())
    # One node's boot volume, the largest volume it may carry, and room to
    # restore such a volume beside the one it replaces.
    assert conventions.NODE_BOOT_VOLUME_GB + 2 * largest <= BLOCK_STORAGE_GB_PER_AD


# --------------------------------------------------------------------------
# The overlay's managed DNS.
# --------------------------------------------------------------------------
# `conventions.overlay.MANAGED_DNS` is the tunnel's resolver
# (physical/gateway.md §2.7). Its servers are drawn from the resolver census
# where it is declared, so no case holds the two together. What is held here is
# the block's relation to what a member keeps of it, to the hosts' zone names
# its search domain has to cover, and to the route table that carries the
# tunnel. That the `physical` program hands it to the network is held where
# that program runs (`test_physical_stack`).

#: What a member keeps of the pushed list: `ZT_MAX_DNS_SERVERS` in the
#: client's `include/ZeroTierOne.h`. A longer list is truncated on the
#: device with no error anywhere.
ZT_MAX_DNS_SERVERS = 4


def test_the_push_fits_what_a_member_keeps() -> None:
    """A list pushed past the bound reaches every member truncated, and nothing reports it."""
    assert len(conventions.overlay.MANAGED_DNS.servers) <= ZT_MAX_DNS_SERVERS


def under(name: str, domain: str) -> bool:
    """Whether `name` is `domain` or a name below it."""
    return name == domain or name.endswith(f'.{domain}')


def _uncovered_search_names(
    hosts: Iterable[conventions.hosts.HostEntry],
    exposures: Iterable[conventions.routes.Exposure],
    domain: str,
) -> list[str]:
    """Every declared host or unheld `Bare` route's host-zone name outside `domain`."""
    routes = conventions.routes
    missed = [host.name for host in hosts if not under(host.name, domain)]
    for exposure in exposures:
        for row in exposure.routes:
            if isinstance(row, routes.Route) and isinstance(row.lan, routes.Bare):
                name = f'{row.host}.{conventions.HOSTS_ZONE}'
                if not under(name, domain):
                    missed.append(name)
    return missed


def test_the_pushed_domain_is_the_hosts_zone_and_covers_declared_hosts_and_bare_routes() -> None:
    """The tunnel pushes `HOSTS_ZONE` so bare labels complete the same way on the tunnel as at home.

    Every declared host under `HOSTS_ZONE` and every unheld `Bare` route's
    `<label>.h.ucw.phd` completion sits under `MANAGED_DNS.domain`. Tested
    against the real tables and against an outside domain so the check cannot
    pass vacuously.
    """
    domain = conventions.overlay.MANAGED_DNS.domain
    hosts = conventions.hosts.validated()
    exposures = tuple(conventions.routes.EXPOSURES.values())

    assert domain == conventions.HOSTS_ZONE
    assert hosts
    assert any(
        isinstance(row, conventions.routes.Route) and isinstance(row.lan, conventions.routes.Bare)
        for exposure in exposures
        for row in exposure.routes
    )
    assert _uncovered_search_names(hosts, exposures, domain) == []
    assert _uncovered_search_names(hosts, exposures, conventions.ZONE_PRIMARY) != []


def test_every_pushed_server_is_a_home_address_only_the_tunnel_reaches() -> None:
    """The block is the tunnel's resolver: its servers are reached from home, or through the tunnel and nothing else.

    A server outside every home network is one a device at home does not
    reach either, and the block's resolution fails wherever the device is.
    And a server some route other than the default one covers is reached
    through a route that every member takes, the shape the overlay's rule
    excludes (physical/gateway.md §2.2): a device that applies the block
    without the tunnel would then reach the resolvers through the gateway's
    ZeroTier process whether it opened the tunnel or not.
    """
    homes = [network.v4 for network in conventions.SITE_NETWORKS]
    routes = conventions.overlay.MANAGED_ROUTES
    servers = conventions.overlay.MANAGED_DNS.servers
    assert servers, 'the block pushes no resolver'
    for server in servers:
        assert any(server in home for home in homes), server
        covering = [route for route in routes if server in route.target]
        assert covering, f'{server}: no route reaches it, the tunnel included'
        assert all(route.target.prefixlen == 0 and route.via is not None for route in covering), (server, covering)


# --------------------------------------------------------------------------
# The exposure census.
# --------------------------------------------------------------------------
# `conventions.routes` makes a row's fields correct together and refuses, where
# a row is constructed, what a type cannot say. What is left is a relation
# between rows, or between a row and what the installation declares elsewhere:
# its zones, its fronts' ports, and the records of the `dns` stack.
#
# Each invariant is a predicate over a census, and each case applies it twice:
# to `conventions.routes.EXPOSURES`, and to a census of its own that breaks it.
# A case that only inspected the census would pass on whatever the census
# happens to hold -- and would keep passing if the predicate stopped checking
# anything at all.

#: A DNS label's shape: letters, digits and interior hyphens, and no dot at all.
DNS_LABEL = re.compile(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?\Z')

#: A DNS label's maximum length, in octets (RFC 1035 §2.3.4), which the shape
#: above does not bound. Counted with `.encode()` because the limit is octets
#: and not characters; a name a row publishes is ASCII by the shape check, so
#: the two counts agree here.
DNS_LABEL_MAX_OCTETS = 63

#: A reason for a row published direct, whose wording no case here reads.
REASON = conventions.routes.Direct('a reason')


def _census(
    exposures: Mapping[str, conventions.routes.Exposure] | None = None,
) -> tuple[conventions.routes.Exposure, ...]:
    return tuple((conventions.routes.EXPOSURES if exposures is None else exposures).values())


def _of(*rows: conventions.routes.RouteRow | conventions.routes.Port) -> dict[str, conventions.routes.Exposure]:
    """A census of one application per row, named after the row."""
    census: dict[str, conventions.routes.Exposure] = {}
    for index, row in enumerate(rows):
        exposure = (
            conventions.routes.Exposure(ports=(row,))
            if isinstance(row, conventions.routes.Port)
            else conventions.routes.Exposure(routes=(row,))
        )
        census[f'app-{index}'] = exposure
    return census


def _route_rows(
    exposures: Iterable[conventions.routes.Exposure],
) -> list[
    tuple[
        conventions.routes.Route
        | conventions.routes.Passthrough
        | conventions.routes.PortRedirect
        | conventions.routes.Apex,
        bool,
    ]
]:
    """Every row by name or apex, and whether the legacy VPS holds it."""
    return [
        (row.row, True) if isinstance(row, conventions.routes.Held) else (row, False)
        for exposure in exposures
        for row in exposure.routes
    ]


def _hosts(exposures: Iterable[conventions.routes.Exposure]) -> list[tuple[conventions.routes.Host, bool]]:
    """Every name a raw port is dialed at from outside, and whether the legacy VPS holds it."""
    return [
        (host.row, True) if isinstance(host, conventions.routes.Held) else (host, False)
        for exposure in exposures
        for port in exposure.ports
        if isinstance(port.internet, conventions.routes.Balancer)
        for host in port.internet.hosts
    ]


def _names(exposures: Iterable[conventions.routes.Exposure]) -> set[str]:
    """Every label a row puts under a zone: a host by name, a raw port's host and its VIP host."""
    census = tuple(exposures)
    names = {row.host for row, _ in _route_rows(census) if not isinstance(row, conventions.routes.Apex)}
    names |= {host.label for host, _ in _hosts(census)}
    names |= {
        side.host
        for exposure in census
        for port in exposure.ports
        for side in (port.lan, port.media)
        if isinstance(side, conventions.routes.Vip)
    }
    return names


def _unknown_zones(exposures: Iterable[conventions.routes.Exposure]) -> set[str]:
    return {
        zone
        for row, _ in _route_rows(exposures)
        if isinstance(row, conventions.routes.Route | conventions.routes.Apex)
        for zone in row.zones
    } - set(conventions.ALL_ZONES)


def test_every_zone_a_row_names_is_one_the_installation_declares() -> None:
    """A misspelled zone is silent in `dns`, which writes rewrites for a domain nobody serves."""
    assert _unknown_zones(_census()) == set()
    assert _unknown_zones(
        _census(_of(conventions.routes.Route('photos', internet=conventions.routes.PROXIED, zones=('ucw.pdh',))))
    ) == {'ucw.pdh'}
    assert _unknown_zones(_census(_of(conventions.routes.Apex(('ucw.pdh',))))) == {'ucw.pdh'}


def test_a_name_a_row_publishes_is_one_dns_label_that_fits() -> None:
    """A row is fanned out across its zones, so it may not carry one, and DNS caps a label at 63 octets.

    A host written out in full would publish `photos.ucw.phd.ucw.phd` in every
    zone the row names, and a longer host matches the shape and is refused by
    Cloudflare at apply time instead -- past the gate, in the one place the
    census exists to keep a name out of.
    """
    too_long = 'a' * 64

    def misshapen(exposures: Iterable[conventions.routes.Exposure]) -> set[str]:
        return {
            name
            for name in _names(exposures)
            if not DNS_LABEL.fullmatch(name) or len(name.encode()) > DNS_LABEL_MAX_OCTETS
        }

    assert misshapen(_census()) == set()
    assert misshapen(_census(_of(conventions.routes.Route('photos.ucw.phd', internet=conventions.routes.PROXIED)))) == {
        'photos.ucw.phd'
    }
    assert misshapen(
        _census(_of(conventions.routes.Port('p', 1, conventions.Transports.TCP, lan=conventions.routes.Vip(too_long))))
    ) == {too_long}


def test_a_row_is_published_in_the_primary_zone_alone_unless_it_says_otherwise() -> None:
    """Every zone a name is published in costs a certificate to cover it.

    Held against `ZONE_PRIMARY` rather than against `PRIMARY_ONLY`, which is
    the value the default *is*: that comparison agrees with any default the
    census is given, every zone included.
    """
    assert conventions.routes.Route('photos', internet=conventions.routes.PROXIED).zones == (conventions.ZONE_PRIMARY,)


#: A redirect on `internet` and `lan`, and the port it sends a client to:
#: TCP on 8443, at the balancer and at the LAN VIP under the redirect's host.
_REDIRECT = conventions.routes.PortRedirect('find', 8443, internet=REASON, lan=conventions.routes.REWRITE)
_BALANCER = conventions.routes.Balancer()
_HOME = conventions.routes.Vip('find')
_TARGET = conventions.routes.Port('find', 8443, conventions.Transports.TCP, internet=_BALANCER, lan=_HOME)


def _redirected(
    *,
    port: int = _TARGET.port,
    transports: conventions.Transports = _TARGET.transports,
    internet: conventions.routes.Balancer | conventions.routes.Dedicated | None = _BALANCER,
    lan: conventions.routes.Vip | None = _HOME,
    media: conventions.routes.Vip | None = None,
) -> conventions.routes.Exposure:
    """`_REDIRECT` beside a port that differs from `_TARGET` in what is given."""
    return conventions.routes.Exposure(
        routes=(_REDIRECT,),
        ports=(conventions.routes.Port('find', port, transports, internet=internet, lan=lan, media=media),),
    )


#: What a type cannot say, each built the way a census would write it, and a
#: row beside it that differs in the one respect and is accepted.
REFUSED: dict[str, tuple[Callable[[], object], Callable[[], object]]] = {
    'a route on no Gateway': (
        lambda: conventions.routes.Route('photos'),
        lambda: conventions.routes.Route('photos', lan=conventions.routes.REWRITE),
    ),
    'a passthrough on no Gateway': (
        lambda: conventions.routes.Passthrough('syncapi'),
        lambda: conventions.routes.Passthrough('syncapi', lan=conventions.routes.REWRITE),
    ),
    'a redirect on no Gateway': (
        lambda: conventions.routes.PortRedirect('syncapi', 8443),
        lambda: conventions.routes.PortRedirect('syncapi', 8443, lan=conventions.routes.REWRITE),
    ),
    'a redirect to port 0': (
        lambda: conventions.routes.PortRedirect('syncapi', 0, lan=conventions.routes.REWRITE),
        lambda: conventions.routes.PortRedirect('syncapi', 8443, lan=conventions.routes.REWRITE),
    ),
    'a redirect on lan and media': (
        lambda: conventions.routes.PortRedirect(
            'syncapi', 8443, lan=conventions.routes.REWRITE, media=conventions.routes.REWRITE
        ),
        lambda: conventions.routes.PortRedirect('syncapi', 8443, media=conventions.routes.REWRITE),
    ),
    'an empty redirect host': (
        lambda: conventions.routes.PortRedirect('', 8443, internet=REASON),
        lambda: conventions.routes.PortRedirect('syncapi', 8443, internet=REASON),
    ),
    'a raw port on no Gateway': (
        lambda: conventions.routes.Port('imap', 1993, conventions.Transports.TCP),
        lambda: conventions.routes.Port('imap', 1993, conventions.Transports.TCP, lan=conventions.routes.Vip('imap')),
    ),
    'an exposure with nothing in it': (
        lambda: conventions.routes.Exposure(),
        lambda: conventions.routes.Exposure(routes=(conventions.routes.Apex(conventions.WEB_ZONES),)),
    ),
    'a route on lan and media': (
        lambda: conventions.routes.Route('tube', lan=conventions.routes.REWRITE, media=conventions.routes.REWRITE),
        lambda: conventions.routes.Route('tube', media=conventions.routes.REWRITE),
    ),
    'a passthrough on lan and media': (
        lambda: conventions.routes.Passthrough(
            'syncapi', lan=conventions.routes.REWRITE, media=conventions.routes.REWRITE
        ),
        lambda: conventions.routes.Passthrough('syncapi', media=conventions.routes.REWRITE),
    ),
    'a raw port on lan and media': (
        lambda: conventions.routes.Port(
            'cast',
            8009,
            conventions.Transports.TCP,
            lan=conventions.routes.Vip('cast'),
            media=conventions.routes.Vip('cast'),
        ),
        lambda: conventions.routes.Port('cast', 8009, conventions.Transports.TCP, media=conventions.routes.Vip('cast')),
    ),
    'an ungated home side with no gate to leave off': (
        lambda: conventions.routes.Route('photos', internet=REASON, lan=conventions.routes.Ungated('a printer')),
        lambda: conventions.routes.Route(
            'photos', internet=REASON, lan=conventions.routes.Ungated('a printer'), gate=conventions.routes.Gate.SESSION
        ),
    ),
    'a gate that stands on no side': (
        lambda: conventions.routes.Route(
            'photos', media=conventions.routes.Ungated('a printer'), gate=conventions.routes.Gate.SESSION
        ),
        lambda: conventions.routes.Route(
            'photos', media=conventions.routes.REWRITE, gate=conventions.routes.Gate.SESSION
        ),
    ),
    'an empty reason': (lambda: conventions.routes.Direct(''), lambda: conventions.routes.Direct('a reason')),
    'an ungated side with an empty reason': (
        lambda: conventions.routes.Ungated(''),
        lambda: conventions.routes.Ungated('a reason'),
    ),
    'a route in no zone': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, zones=()),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, zones=conventions.PRIMARY_ONLY),
    ),
    'an apex of no zone': (
        lambda: conventions.routes.Apex(()),
        lambda: conventions.routes.Apex(conventions.PRIMARY_ONLY),
    ),
    'an empty host': (
        lambda: conventions.routes.Route('', internet=conventions.routes.PROXIED),
        lambda: conventions.routes.Route('www', internet=conventions.routes.PROXIED),
    ),
    'a route at a path with no slash': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('api',)),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api',)),
    ),
    'a route at a path with an empty segment': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api//v1',)),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api/v1',)),
    ),
    'a route at a path that ends in a dot segment': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api/..',)),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api/.well-known',)),
    ),
    'a route at a path with an encoded slash': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api%2fv1',)),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api%20v1',)),
    ),
    'a route at a path with a fragment': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api#v1',)),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api',)),
    ),
    'a route at a path longer than a match takes': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/' + 'a' * 1024,)),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/' + 'a' * 1023,)),
    ),
    'a route at a path twice': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api', '/api')),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, paths=('/api', '/api/')),
    ),
    'a part at a path with no slash': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, parts=('api',)),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, parts=('/api',)),
    ),
    'a part at a path that ends in a slash': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, parts=('/api/',)),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, parts=('/api',)),
    ),
    'a part twice': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, parts=('/api', '/api')),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, parts=('/api', '/apis')),
    ),
    'a part under another': (
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, parts=('/api/v1', '/api')),
        lambda: conventions.routes.Route('photos', internet=conventions.routes.PROXIED, parts=('/api/v1', '/api/v2')),
    ),
    'a path of a route under its part': (
        lambda: conventions.routes.Route(
            'photos', internet=conventions.routes.PROXIED, paths=('/api/v1',), parts=('/api',)
        ),
        lambda: conventions.routes.Route(
            'photos', internet=conventions.routes.PROXIED, paths=('/apis',), parts=('/api',)
        ),
    ),
    'the apex as a host': (
        lambda: conventions.routes.Route('@', internet=conventions.routes.PROXIED),
        lambda: conventions.routes.Route('www', internet=conventions.routes.PROXIED),
    ),
    'an empty passthrough host': (
        lambda: conventions.routes.Passthrough('', internet=REASON),
        lambda: conventions.routes.Passthrough('syncapi', internet=REASON),
    ),
    'an empty raw host': (lambda: conventions.routes.Host(''), lambda: conventions.routes.Host('syncapi')),
    'the apex as a raw host': (lambda: conventions.routes.Host('@'), lambda: conventions.routes.Host('syncapi')),
    'an empty VIP host': (lambda: conventions.routes.Vip(''), lambda: conventions.routes.Vip('imap')),
    'one service under two names': (
        lambda: conventions.routes.Exposure(
            routes=(
                conventions.routes.Route('photos', internet=REASON),
                conventions.routes.Route('photos-home', lan=conventions.routes.REWRITE),
            )
        ),
        lambda: conventions.routes.Exposure(
            routes=(conventions.routes.Route('photos', internet=REASON, lan=conventions.routes.REWRITE),)
        ),
    ),
    'one service under two names, one of them held': (
        lambda: conventions.routes.Exposure(
            routes=(
                conventions.routes.Held(conventions.routes.Route('photos', internet=REASON)),
                conventions.routes.Route('photos-home', lan=conventions.routes.REWRITE),
            )
        ),
        lambda: conventions.routes.Exposure(
            routes=(
                conventions.routes.Held(conventions.routes.Route('photos', internet=REASON)),
                conventions.routes.Route('photos-www', internet=REASON),
            )
        ),
    ),
    'a device beside a raw port': (
        lambda: conventions.routes.Exposure(
            routes=(conventions.routes.Route('haos', internet=conventions.routes.PROXIED),),
            ports=(conventions.routes.Port('p', 1, conventions.Transports.TCP, lan=conventions.routes.Vip('p')),),
            device=conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 8123),
        ),
        lambda: conventions.routes.Exposure(
            routes=(conventions.routes.Route('haos', internet=conventions.routes.PROXIED),),
            device=conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 8123),
        ),
    ),
    'a device beside a passthrough': (
        lambda: conventions.routes.Exposure(
            routes=(conventions.routes.Passthrough('haos', internet=REASON),),
            device=conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 8123),
        ),
        lambda: conventions.routes.Exposure(
            routes=(conventions.routes.Route('haos', internet=REASON),),
            device=conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 8123),
        ),
    ),
    'a device beside an apex': (
        lambda: conventions.routes.Exposure(
            routes=(
                conventions.routes.Apex(conventions.WEB_ZONES),
                conventions.routes.Route('www', internet=conventions.routes.PROXIED),
            ),
            device=conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 8123),
        ),
        lambda: conventions.routes.Exposure(
            routes=(conventions.routes.Route('www', internet=conventions.routes.PROXIED),),
            device=conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 8123),
        ),
    ),
    'a raw port with no name': (
        lambda: conventions.routes.Port('', 1993, conventions.Transports.TCP, lan=conventions.routes.Vip('imap')),
        lambda: conventions.routes.Port('imap', 1993, conventions.Transports.TCP, lan=conventions.routes.Vip('imap')),
    ),
    'a raw port on port 0': (
        lambda: conventions.routes.Port('imap', 0, conventions.Transports.TCP, lan=conventions.routes.Vip('imap')),
        lambda: conventions.routes.Port('imap', 65535, conventions.Transports.TCP, lan=conventions.routes.Vip('imap')),
    ),
    'a raw port past the sixteen bits': (
        lambda: conventions.routes.Port('imap', 65536, conventions.Transports.TCP, lan=conventions.routes.Vip('imap')),
        lambda: conventions.routes.Port('imap', 1, conventions.Transports.TCP, lan=conventions.routes.Vip('imap')),
    ),
    'a device on port 0': (
        lambda: conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 0),
        lambda: conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 8123),
    ),
    'a balancer naming one host twice': (
        lambda: conventions.routes.Balancer(
            (conventions.routes.Host('syncapi'), conventions.routes.Held(conventions.routes.Host('syncapi')))
        ),
        lambda: conventions.routes.Balancer(
            (conventions.routes.Host('syncapi'), conventions.routes.Held(conventions.routes.Host('btsync')))
        ),
    ),
    'a heard side in no multicast group': (
        lambda: conventions.routes.Heard(ipaddress.IPv4Address('192.168.1.1')),
        lambda: conventions.routes.Heard(ipaddress.IPv4Address('239.255.255.250')),
    ),
    'a heard side on a port served on TCP': (
        lambda: conventions.routes.Port(
            'discovery', 7359, conventions.Transports.TCP_AND_UDP, media=conventions.routes.Heard()
        ),
        lambda: conventions.routes.Port(
            'discovery', 7359, conventions.Transports.UDP, media=conventions.routes.Heard()
        ),
    ),
    'a redirect to a port its exposure lacks': (
        lambda: _redirected(port=8444),
        lambda: _redirected(),
    ),
    'a redirect to a port of another exposure': (
        lambda: conventions.routes.Exposure(routes=(conventions.routes.Held(_REDIRECT),)),
        lambda: conventions.routes.Exposure(routes=(conventions.routes.Held(_REDIRECT),), ports=(_TARGET,)),
    ),
    'a redirect on internet to a port off the balancer': (
        lambda: _redirected(internet=conventions.routes.Dedicated()),
        lambda: _redirected(internet=conventions.routes.Balancer((conventions.routes.Host('find'),))),
    ),
    'a redirect on internet to a port only at home': (
        lambda: _redirected(internet=None),
        lambda: conventions.routes.Exposure(
            routes=(conventions.routes.PortRedirect('find', 8443, lan=conventions.routes.REWRITE),),
            ports=(
                conventions.routes.Port('find', 8443, conventions.Transports.TCP, lan=conventions.routes.Vip('find')),
            ),
        ),
    ),
    'a redirect home to a port at the other VIP': (
        lambda: _redirected(lan=None, media=conventions.routes.Vip('find')),
        lambda: _redirected(),
    ),
    'a redirect home to a port at its VIP under another name': (
        lambda: _redirected(lan=conventions.routes.Vip('other')),
        lambda: _redirected(lan=conventions.routes.Vip('find')),
    ),
    'a redirect to a port on UDP alone': (
        lambda: _redirected(transports=conventions.Transports.UDP),
        lambda: _redirected(transports=conventions.Transports.TCP_AND_UDP),
    ),
}


@pytest.mark.parametrize('case', list(REFUSED))
def test_what_a_type_cannot_say_is_refused_where_the_row_is_built(case: str) -> None:
    """The census does not load while it holds one, so no reader is ever handed one."""
    refused, accepted = REFUSED[case]

    _ = accepted()
    with pytest.raises(ValueError):
        _ = refused()


def test_a_device_backs_a_held_route() -> None:
    """A device's relay serves its name while the legacy VPS still publishes it, which is how its land is verified."""
    exposure = conventions.routes.Exposure(
        routes=(
            conventions.routes.Held(
                conventions.routes.Route('haos', internet=conventions.routes.PROXIED, media=conventions.routes.REWRITE)
            ),
        ),
        device=conventions.routes.Device(conventions.HOME_ASSISTANT.v4, 8123),
    )

    assert exposure.device is not None


def test_each_shape_publishes_the_records_its_internet_side_states() -> None:
    """A row of each shape, and the public names it implies, against literals.

    A row on `internet` publishes a CNAME in each zone it names, to the
    cluster's front, proxied or direct with its reason, or to the home
    site's, direct; a raw port's host is published direct, in the
    primary. A held row, an apex, a row on a home Gateway alone, and a heard
    side publish none, and rows that share a host publish one record.
    """
    census = _of(
        conventions.routes.Route('www', internet=conventions.routes.PROXIED, zones=conventions.WEB_ZONES),
        conventions.routes.Route(
            'photos', internet=conventions.routes.Direct('uploads'), lan=conventions.routes.REWRITE
        ),
        conventions.routes.Route('files', internet=conventions.routes.SiteForward(), lan=conventions.routes.REWRITE),
        conventions.routes.Route('go', lan=conventions.routes.BARE),
        conventions.routes.Apex(conventions.WEB_ZONES),
        conventions.routes.Held(conventions.routes.Route('auth', internet=conventions.routes.PROXIED)),
        conventions.routes.Passthrough(
            'syncapi', internet=conventions.routes.Direct('client certificates'), lan=conventions.routes.REWRITE
        ),
        conventions.routes.Port(
            'syncthing',
            22000,
            conventions.Transports.TCP_AND_UDP,
            internet=conventions.routes.Balancer(
                (conventions.routes.Host('syncapi'), conventions.routes.Held(conventions.routes.Host('btsync')))
            ),
            lan=conventions.routes.Vip('syncapi'),
        ),
        conventions.routes.Port('hath', 60011, conventions.Transports.TCP, internet=conventions.routes.Dedicated()),
        conventions.routes.Port('discovery', 7359, conventions.Transports.UDP, media=conventions.routes.Heard()),
    )

    assert conventions.routes.public_names(_census(census)) == (
        conventions.routes.PublicName('www', 'unlimited-code.works', conventions.FRONT_CLUSTER, ''),
        conventions.routes.PublicName('www', 'unlimitedcodeworks.xyz', conventions.FRONT_CLUSTER, ''),
        conventions.routes.PublicName('photos', 'unlimited-code.works', conventions.FRONT_CLUSTER, 'uploads'),
        conventions.routes.PublicName(
            'files', 'unlimited-code.works', conventions.FRONT_HOME, conventions.routes.SITE_FORWARD
        ),
        conventions.routes.PublicName(
            'syncapi', 'unlimited-code.works', conventions.FRONT_CLUSTER, 'client certificates'
        ),
    )


def test_a_redirect_publishes_its_host_direct_in_the_primary_and_a_held_one_nothing() -> None:
    """The name it answers is the name its port is dialed at, which a raw port cannot reach through the proxy."""
    published = conventions.routes.Exposure(routes=(_REDIRECT,), ports=(_TARGET,))
    held = conventions.routes.Exposure(routes=(conventions.routes.Held(_REDIRECT),), ports=(_TARGET,))

    assert conventions.routes.public_names((published,)) == (
        conventions.routes.PublicName('find', conventions.ZONE_PRIMARY, conventions.FRONT_CLUSTER, 'a reason'),
    )
    assert conventions.routes.public_names((held,)) == ()


def test_the_served_zones_are_the_primary_and_every_zone_a_row_takes_a_certificate_in() -> None:
    """Two programs derive one set: `k8s-base` declares a certificate per zone, `credentials` scopes a token to it.

    A route or an apex takes its zones' certificates whether held or not,
    since verifying a held row needs them; a passthrough and a raw port's
    host take none, since the pod holds the one and the other is no TLS of the
    cluster's. The primary is served by definition, whatever the rows say.
    """
    cohost = 'unlimitedcodeworks.xyz'
    census = _of(
        conventions.routes.Held(conventions.routes.Route('game', internet=conventions.routes.PROXIED, zones=(cohost,))),
        conventions.routes.Apex(('jiahui.love',)),
        conventions.routes.Passthrough('syncapi', internet=REASON),
        conventions.routes.Port(
            'syncthing',
            22000,
            conventions.Transports.TCP,
            internet=conventions.routes.Balancer((conventions.routes.Host('syncapi'),)),
        ),
    )

    assert conventions.routes.served_zones(()) == (conventions.ZONE_PRIMARY,)
    assert conventions.routes.served_zones(_census(census)) == (conventions.ZONE_PRIMARY, cohost, 'jiahui.love')


def test_the_apex_zones_are_each_zone_an_apex_names_once_in_census_order() -> None:
    """One resource per zone is declared from this, in this order, so a zone two rows name is one, where it came first."""
    census = _of(
        conventions.routes.Apex(('b.example', 'a.example')),
        conventions.routes.Route('www', internet=conventions.routes.PROXIED, zones=('d.example',)),
        conventions.routes.Apex(('a.example', 'c.example')),
    )

    assert conventions.routes.apex_zones(_census(census)) == ('b.example', 'a.example', 'c.example')


# A front is an address a port is claimed at: the balancer, the dedicated
# node's address, the worker's behind the site's forward, and the `lan` and
# `media` VIPs. A Gateway answers at each, so each has the Gateways' ports
# besides its raw rows, and the balancer the management ports as well.
type Claim = tuple[str, int, str]


def _claims(exposures: Iterable[conventions.routes.Exposure]) -> list[Claim]:
    """Every port claimed on a front, by front, port and protocol."""
    gateway = [(port, 'tcp') for port in conventions.GATEWAY_PORTS]
    claims: list[Claim] = [('balancer', port, 'tcp') for port in conventions.MANAGEMENT_PORTS]
    fronted = ('balancer', 'dedicated', 'site', 'lan', 'media')
    claims += [(front, port, protocol) for front in fronted for port, protocol in gateway]
    for port in conventions.routes.ports(exposures):
        fronts: list[str] = []
        match port.internet:
            case conventions.routes.Balancer():
                fronts.append('balancer')
            case conventions.routes.Dedicated():
                fronts.append('dedicated')
            case conventions.routes.SiteForward():
                fronts.append('site')
            case None:
                pass
        fronts += [front for front, side in (('lan', port.lan), ('media', port.media)) if side is not None]
        claims += [(front, port.port, protocol) for front in fronts for protocol in port.transports.protocols]
    return claims


def _claimed_twice(exposures: Iterable[conventions.routes.Exposure]) -> list[Claim]:
    claims = _claims(exposures)
    return sorted({claim for claim in claims if claims.count(claim) > 1})


def test_a_port_is_claimed_once_on_each_front() -> None:
    """Two rows on one port at one address are two Services the address cannot tell apart.

    The Gateways' ports count on every front, since a Gateway answers at each,
    so a raw port on 443 is as much a collision as two raw rows on one port.
    The same port on two fronts is two addresses and no collision.
    """
    assert _claimed_twice(_census()) == []
    assert _claimed_twice(
        _census(
            _of(
                conventions.routes.Port('a', 4000, conventions.Transports.TCP, internet=conventions.routes.Balancer()),
                conventions.routes.Port(
                    'b', 4000, conventions.Transports.TCP_AND_UDP, internet=conventions.routes.Balancer()
                ),
            )
        )
    ) == [('balancer', 4000, 'tcp')]
    for front, raw in (
        ('lan', conventions.routes.Port('raw', 443, conventions.Transports.TCP, lan=conventions.routes.Vip('raw'))),
        (
            'site',
            conventions.routes.Port('raw', 443, conventions.Transports.TCP, internet=conventions.routes.SiteForward()),
        ),
    ):
        assert _claimed_twice(_census(_of(raw))) == [(front, 443, 'tcp')]
    assert (
        _claimed_twice(
            _census(
                _of(
                    conventions.routes.Port(
                        'a', 4000, conventions.Transports.TCP, internet=conventions.routes.Dedicated()
                    ),
                    conventions.routes.Port(
                        'b', 4000, conventions.Transports.TCP, internet=conventions.routes.Balancer()
                    ),
                )
            )
        )
        == []
    )


def _repeated_port_names(exposures: Iterable[conventions.routes.Exposure]) -> list[str]:
    names = [row.name for row in conventions.routes.ports(exposures)]
    return sorted({name for name in names if names.count(name) > 1})


def test_no_two_raw_ports_share_a_name_whatever_their_fronts() -> None:
    """A raw port's name is what everything declared for it is named after, on every front.

    The balancer's listeners, the site's forward and the Services each take
    it, so two rows of one name collide wherever both are declared, inside
    one exposure or across two, and on fronts the balancer has no part in.
    """
    assert _repeated_port_names(_census()) == []
    assert _repeated_port_names(
        _census(
            _of(
                conventions.routes.Port(
                    'peer', 4000, conventions.Transports.TCP, internet=conventions.routes.Dedicated()
                ),
                conventions.routes.Port('peer', 4001, conventions.Transports.TCP, lan=conventions.routes.Vip('peer')),
            )
        )
    ) == ['peer']
    one_exposure = conventions.routes.Exposure(
        ports=(
            conventions.routes.Port(
                'peer', 4000, conventions.Transports.TCP, internet=conventions.routes.SiteForward()
            ),
            conventions.routes.Port('peer', 4001, conventions.Transports.UDP, media=conventions.routes.Heard()),
        )
    )
    assert _repeated_port_names((one_exposure,)) == ['peer']


#: OCI's network load balancer holds at most fifty listeners and fifty backend
#: sets (OCI: Network Load Balancer, "Limits"), the service's limits rather
#: than a decision of this program.
#: https://docs.oracle.com/en-us/iaas/Content/NetworkLoadBalancer/introduction.htm#LimitsNLBResources
NLB_LISTENER_LIMIT = 50


def test_the_balancers_names_are_distinct_and_fit_its_limit() -> None:
    """The management ports, the Gateways' ports and the raw ports at the balancer share one balancer, and one namespace on it.

    Each is a listener and a backend set per family, named after the field
    or the row, and after it and the family for IPv6 (rfc-007 §5.3). A row
    named after a field, or after one with the family appended, would claim a
    listener the cluster endpoint or the Gateways already hold; and the
    lists together, twice over, are what the balancer's limit counts.
    """
    fronted = [row.name for row in conventions.routes.ports() if isinstance(row.internet, conventions.routes.Balancer)]
    fields = [*conventions.ManagementPorts._fields, *conventions.GatewayPorts._fields]
    names = [*fields, *fronted]
    on_the_balancer = [*names, *(f'{name}-ipv6' for name in names)]

    assert not set(fronted) & set(fields), fronted
    assert len(on_the_balancer) == len(set(on_the_balancer)), on_the_balancer
    assert len(on_the_balancer) <= NLB_LISTENER_LIMIT


# One host, one answer. Rows that share a host publish one record and one
# rewrite, so they have to agree on both: a `Host` shares only with a row
# published direct at the cluster's front, since a proxied record would hide
# the raw port and the home site's front has no such port; every row
# with a home side, and every VIP host, answers at one VIP; and two rows by
# name are two services on one name, whatever they set.

#: What a claimant says of a shared name: the record it publishes (`None` for
#: none, else the front it leads to and whether it is proxied), and the VIP a
#: home client is answered with (`None` for none). `NEUTRAL` is a claimant that
#: says nothing of that half.
NEUTRAL = 'neutral'
type Side = str | tuple[str, bool] | ipaddress.IPv4Address | None


def _sharing(exposures: Iterable[conventions.routes.Exposure]) -> dict[tuple[str, str], list[tuple[str, Side, Side]]]:
    """Every name, in each zone, with what each row on it says of its record and its rewrite."""
    pool = conventions.LAN_POOL
    claims: dict[tuple[str, str], list[tuple[str, Side, Side]]] = {}
    census = tuple(exposures)
    for row, _ in _route_rows(census):
        if isinstance(row, conventions.routes.Apex):
            continue
        front = (
            conventions.FRONT_HOME
            if isinstance(row.internet, conventions.routes.SiteForward)
            else conventions.FRONT_CLUSTER
        )
        record: Side = (
            None if row.internet is None else (front.name, isinstance(row.internet, conventions.routes.Proxied))
        )
        vip: Side = pool.default_vip.v4 if row.lan is not None else pool.media_vip.v4 if row.media is not None else None
        for zone in row.zones:
            claims.setdefault((row.host, zone), []).append(('by name', record, vip))
    for host, _ in _hosts(census):
        claims.setdefault((host.label, conventions.ZONE_PRIMARY), []).append(
            ('raw', (conventions.FRONT_CLUSTER.name, False), NEUTRAL)
        )
    for port in conventions.routes.ports(census):
        for side, vip in ((port.lan, pool.default_vip.v4), (port.media, pool.media_vip.v4)):
            if isinstance(side, conventions.routes.Vip):
                claims.setdefault((side.host, conventions.ZONE_PRIMARY), []).append(('raw', NEUTRAL, vip))
    return claims


def _two_answers(exposures: Iterable[conventions.routes.Exposure]) -> list[tuple[str, str]]:
    """Every name whose rows disagree on its record or its rewrite, or that two rows by name claim."""
    found: list[tuple[str, str]] = []
    for name, claims in _sharing(exposures).items():
        records = {record for _, record, _ in claims if record != NEUTRAL}
        rewrites = {vip for _, _, vip in claims if vip != NEUTRAL}
        if len(records) > 1 or len(rewrites) > 1 or [kind for kind, _, _ in claims].count('by name') > 1:
            found.append(name)
    return sorted(found)


def test_rows_that_share_a_host_give_it_one_record_and_one_rewrite() -> None:
    """The discovery server's redirect and its port, and the peer port, share `syncapi`, and agree on it.

    A raw port's host on a proxied name would publish the proxy's address for
    a port the proxy does not carry, one on a name at the home site's front
    would publish that site's address for a port the balancer carries, and a
    raw port at the LAN VIP for a name the media VIP answers would rewrite one
    name to two addresses. Anything else sharing a name, two routes on it
    included, is a second service on it.
    """
    discovery = conventions.routes.Exposure(
        routes=(conventions.routes.PortRedirect('syncapi', 8443, internet=REASON, lan=conventions.routes.REWRITE),),
        ports=(
            conventions.routes.Port(
                'stdiscosrv',
                8443,
                conventions.Transports.TCP,
                internet=conventions.routes.Balancer(),
                lan=conventions.routes.Vip('syncapi'),
            ),
        ),
    )
    peer = conventions.routes.Port(
        'syncthing',
        22000,
        conventions.Transports.TCP_AND_UDP,
        internet=conventions.routes.Balancer((conventions.routes.Host('syncapi'),)),
        lan=conventions.routes.Vip('syncapi'),
    )
    primary = conventions.ZONE_PRIMARY

    assert _two_answers(_census()) == []
    assert _two_answers(_census({'stdiscosrv': discovery, **_of(peer)})) == []
    assert _two_answers(
        _census({'stdiscosrv': discovery, **_of(conventions.routes.Route('syncapi', internet=REASON))})
    ) == [('syncapi', primary)]
    assert _two_answers(
        _census(
            _of(
                conventions.routes.Route('tube', internet=conventions.routes.PROXIED, media=conventions.routes.REWRITE),
                conventions.routes.Port('tube', 8096, conventions.Transports.TCP, lan=conventions.routes.Vip('tube')),
            )
        )
    ) == [('tube', primary)]
    for internet in (conventions.routes.PROXIED, conventions.routes.SiteForward()):
        assert _two_answers(
            _census(
                _of(
                    conventions.routes.Route('sync', internet=internet),
                    conventions.routes.Port(
                        'sync',
                        22000,
                        conventions.Transports.TCP,
                        internet=conventions.routes.Balancer((conventions.routes.Host('sync'),)),
                    ),
                )
            )
        ) == [('sync', primary)], internet
    assert _two_answers(
        _census(
            _of(
                conventions.routes.Route('auth', internet=conventions.routes.PROXIED),
                conventions.routes.Route('auth', internet=conventions.routes.PROXIED),
            )
        )
    ) == [('auth', primary)]


def _cut(exposure: conventions.routes.Exposure) -> conventions.routes.Exposure:
    """The exposure once every cut has run: each row and each raw port's host with its `Held` taken off."""
    ports = tuple(
        dataclasses.replace(
            port,
            internet=conventions.routes.Balancer(
                tuple(host.row if isinstance(host, conventions.routes.Held) else host for host in port.internet.hosts)
            ),
        )
        if isinstance(port.internet, conventions.routes.Balancer)
        else port
        for port in exposure.ports
    )
    rows = tuple(row.row if isinstance(row, conventions.routes.Held) else row for row in exposure.routes)
    return conventions.routes.Exposure(routes=rows, ports=ports, device=exposure.device)


def test_the_census_with_every_held_row_cut_publishes_each_name_once_with_one_answer() -> None:
    """Each cut only takes a wrapper off, so the census it leaves has to hold too.

    A held name publishes nothing, so two exposures that will both publish
    it, or two rows that will disagree on it, pass every check until the cut
    that unwraps them. The census with every wrapper taken off is the one a
    later cut lands in, and it is held to both checks now: each name
    published by one exposure, since the `apps` program declares each
    exposure's records (`published_once`), and one answer per name.
    """
    peer = conventions.routes.Port(
        'peer',
        22000,
        conventions.Transports.TCP,
        internet=conventions.routes.Balancer((conventions.routes.Held(conventions.routes.Host('find')),)),
        lan=_HOME,
    )
    both = {
        'discovery': conventions.routes.Exposure(routes=(conventions.routes.Held(_REDIRECT),), ports=(_TARGET,)),
        **_of(peer),
    }

    cut = tuple(map(_cut, _census()))
    published_once(cut)
    assert _two_answers(cut) == []
    # Held, the two publish nothing; cut, both publish `find`.
    published_once(_census(both))
    with pytest.raises(ValueError, match=rf'find\.{conventions.ZONE_PRIMARY}'):
        published_once(tuple(map(_cut, _census(both))))


# A row on `internet` is held exactly while the `dns` stack points its name at
# the legacy VPS (rfc-008 §3.3): by its address or its anchor, in an
# application's block of `legacy.py` or in the parked zones' web origin. A
# row on a home Gateway alone publishes nothing to collide with such a
# record, and is never held.


def _points_at_the_vps(blocks: Iterable[Block]) -> set[tuple[str, str]]:
    """Every name, in each zone, whose record names the legacy VPS by its address or its anchor."""
    anchor = dns_legacy.ANCHOR_ARCHVPS.removesuffix(f'.{conventions.ZONE_PRIMARY}')
    return {
        (record.label, zone)
        for block in blocks
        for record in block.records
        if record.content in (dns_legacy.IP_ARCHVPS, dns_legacy.ANCHOR_ARCHVPS) and record.label != anchor
        for zone in block.zones
    }


def _held_out_of_step(exposures: Iterable[conventions.routes.Exposure], blocks: Iterable[Block]) -> list[str]:
    """Every row whose wrapper disagrees with the records: held without one, published beside one, or home-only and held."""
    pointed = _points_at_the_vps(blocks)
    census = tuple(exposures)
    rows: list[tuple[str, tuple[str, ...], bool, bool]] = [
        (row.host, row.zones, row.internet is not None, is_held)
        for row, is_held in _route_rows(census)
        if not isinstance(row, conventions.routes.Apex)
    ]
    rows += [(host.label, conventions.PRIMARY_ONLY, True, is_held) for host, is_held in _hosts(census)]
    return sorted(
        host
        for host, zones, on_internet, is_held in rows
        if is_held != (on_internet and any((host, zone) in pointed for zone in zones))
    )


def _dns_blocks() -> tuple[Block, ...]:
    anchors = dns_base.AnchorAddresses(
        cluster_v4='203.0.113.10',
        cluster_v6='2001:db8::10',
    )
    return (*dns_base.blocks(anchors=anchors), *dns_legacy.LEGACY)


def test_a_row_is_held_exactly_while_the_dns_stack_points_its_name_at_the_legacy_vps() -> None:
    """A land that forgets the wrapper collides with the legacy record; a cut that keeps it publishes nothing.

    Cloudflare refuses a record beside one of the same name, so a row
    published while the legacy record stands fails its first apply; and a
    wrapper kept after the record went leaves the name resolving nowhere.
    """
    vps = dns_record.Block(conventions.PRIMARY_ONLY, (dns_record.cname('spool', dns_legacy.ANCHOR_ARCHVPS),))

    assert _held_out_of_step(_census(), _dns_blocks()) == []
    assert (
        _held_out_of_step(
            _census(
                _of(conventions.routes.Held(conventions.routes.Route('spool', internet=conventions.routes.PROXIED)))
            ),
            [vps],
        )
        == []
    )
    # A land that forgets the wrapper.
    assert _held_out_of_step(
        _census(_of(conventions.routes.Route('spool', internet=conventions.routes.PROXIED))), [vps]
    ) == ['spool']
    # A cut that deletes the record and keeps the wrapper.
    assert _held_out_of_step(
        _census(_of(conventions.routes.Held(conventions.routes.Route('spool', internet=conventions.routes.PROXIED)))),
        [],
    ) == ['spool']
    # A raw port's host, both ways.
    held_host = conventions.routes.Port(
        'p',
        1,
        conventions.Transports.TCP,
        internet=conventions.routes.Balancer((conventions.routes.Held(conventions.routes.Host('spool')),)),
    )
    assert _held_out_of_step(_census(_of(held_host)), [vps]) == []
    assert _held_out_of_step(_census(_of(held_host)), []) == ['spool']
    # A home-only row, whether or not the name still has a legacy record.
    for blocks in ([vps], []):
        assert _held_out_of_step(
            _census(_of(conventions.routes.Held(conventions.routes.Route('spool', lan=conventions.routes.REWRITE)))),
            blocks,
        ) == ['spool']
        assert (
            _held_out_of_step(_census(_of(conventions.routes.Route('spool', lan=conventions.routes.REWRITE))), blocks)
            == []
        )


# --------------------------------------------------------------------------
# The single sign-on census.
# --------------------------------------------------------------------------
# `conventions.sso` refuses, where a client is built, what a client cannot
# mean. What is left is a relation between clients, or between a client and
# the names the installation answers: the exposure census and the records of
# the `dns` stack. Each relation case applies its predicate to
# `conventions.sso.CLIENTS` and to a census of its own that breaks it, as the
# exposure census's cases do.


def _client(
    host: str = 'photos', *, name: str = 'immich', zone: str = conventions.ZONE_PRIMARY
) -> conventions.sso.Client:
    """A client that builds, under the host and the name it is given."""
    return conventions.sso.Client(
        name,
        host,
        ('/auth/login',),
        policy=(conventions.sso.Grant('users', conventions.sso.Factor.TWO),),
        token_endpoint_auth=conventions.sso.TokenEndpointAuth.POST,
        scopes=(conventions.sso.Scope.OPENID,),
        zone=zone,
    )


def _unanswered_clients(
    clients: Iterable[conventions.sso.Client], exposures: Iterable[conventions.routes.Exposure], blocks: Iterable[Block]
) -> list[str]:
    """Every client whose host, in its zone, no route row publishes and no record points at the legacy VPS."""
    answered = {(name.host, name.zone) for name in conventions.routes.public_names(exposures)} | _points_at_the_vps(
        blocks
    )
    return sorted(client.name for client in clients if (client.host, client.zone) not in answered)


def test_every_clients_host_is_a_name_a_row_publishes_or_the_dns_stack_points_at_the_legacy_vps() -> None:
    """A redirect address under a name nothing answers is a sign-in that lands nowhere.

    The census carries every legacy client from Wave A1 on, so a client whose
    application has not moved is answered by the legacy record, and one whose
    application has is answered by its row; a zone the name is not answered
    in is no better than a name nobody answers.
    """
    vps = dns_record.Block(conventions.PRIMARY_ONLY, (dns_record.cname('photos', dns_legacy.ANCHOR_ARCHVPS),))
    published = _census(_of(conventions.routes.Route('photos', internet=conventions.routes.PROXIED)))

    assert _unanswered_clients(conventions.sso.CLIENTS, _census(), _dns_blocks()) == []
    assert _unanswered_clients([_client()], (), [vps]) == []
    assert _unanswered_clients([_client()], published, []) == []
    # A client under a name nobody publishes.
    assert _unanswered_clients([_client('photo')], published, [vps]) == ['immich']
    # A row on a home Gateway alone publishes no name a browser outside reaches.
    assert _unanswered_clients(
        [_client()], _census(_of(conventions.routes.Route('photos', lan=conventions.routes.REWRITE))), []
    ) == ['immich']
    # The name, answered in another zone than the client's.
    assert _unanswered_clients([_client(zone='unlimitedcodeworks.xyz')], published, [vps]) == ['immich']


#: Each client's application, the key of its exposure, by the client's name
#: (`conventions.sso.application`), as the programs pair them.
PAIRED: Mapping[str, str] = {client.name: conventions.sso.application(client) for client in conventions.sso.CLIENTS}


def _clients_served_otherwise(
    clients: Iterable[conventions.sso.Client],
    exposures: Mapping[str, conventions.routes.Exposure],
    paired: Mapping[str, str],
) -> list[str]:
    """Every client whose host its application's exposure does not serve as a sign-in needs it served.

    A client's application is the key `paired` gives its name, or its name
    where `paired` gives none. That is a client whose application's exposure
    holds no row at the client's host in its zone; or one for which a row at
    that host, held or not, is another application's, is off `internet` or
    gated there, or is published in a second zone.
    """
    served_otherwise: list[str] = []
    for client in clients:
        own = paired.get(client.name, client.name)
        rows = [
            (application, row)
            for application, exposure in exposures.items()
            for row in map(conventions.routes.unwrapped, exposure.routes)
            if not isinstance(row, conventions.routes.Apex) and row.host == client.host and client.zone in row.zones
        ]
        if (own in exposures and all(application != own for application, _ in rows)) or any(
            application != own
            or row.internet is None
            or (isinstance(row, conventions.routes.Route) and row.gate is not None)
            or row.zones != (client.zone,)
            for application, row in rows
        ):
            served_otherwise.append(client.name)
    return sorted(served_otherwise)


def test_every_clients_host_is_its_applications_ungated_route_on_internet_in_its_zone_alone() -> None:
    """The portal sends a browser back to the client's host, so that name is where its application signs it in.

    A client is paired with its application's exposure, which is the one of
    its own name, as the exposure census keys each exposure, but for a client
    whose application is keyed by another (`conventions.sso.application`, `PAIRED`).
    So the name is a row of that application's: another's would answer the
    return. It is on `internet`, where a browser anywhere
    returns. It carries no gate: the application signs its users in itself,
    through the portal, so a gate is a second sign-in in front of it, which
    what reaches it with no portal session -- a native app, a federated
    server -- never passes. And it is in the client's zone alone, since the
    portal registers no other public name for the client (`conventions.sso.Client.zone`).
    """
    served = conventions.routes.Route('photos', internet=conventions.routes.PROXIED)

    assert _clients_served_otherwise(conventions.sso.CLIENTS, conventions.routes.EXPOSURES, PAIRED) == []
    assert _clients_served_otherwise([_client()], {'immich': conventions.routes.Exposure(routes=(served,))}, {}) == []
    assert (
        _clients_served_otherwise(
            [_client()], {'immich': conventions.routes.Exposure(routes=(conventions.routes.Held(served),))}, {}
        )
        == []
    )
    # An application the census does not hold yet asks nothing of its client.
    assert _clients_served_otherwise([_client()], {}, {}) == []
    # Its exposure, at another name.
    assert _clients_served_otherwise(
        [_client()], {'immich': conventions.routes.Exposure(routes=(dataclasses.replace(served, host='photo'),))}, {}
    ) == ['immich']
    # Another application's row at the name.
    assert _clients_served_otherwise([_client()], {'other': conventions.routes.Exposure(routes=(served,))}, {}) == [
        'immich'
    ]
    # Paired with an exposure of another name: served by that one's row, and
    # by no row of the exposure of its own name.
    paired = {'immich': 'photos'}
    assert (
        _clients_served_otherwise([_client()], {'photos': conventions.routes.Exposure(routes=(served,))}, paired) == []
    )
    assert _clients_served_otherwise(
        [_client()], {'immich': conventions.routes.Exposure(routes=(served,))}, paired
    ) == ['immich']
    # Gated, on a home Gateway alone, and in a second zone beside.
    for row in (
        conventions.routes.Route('photos', internet=conventions.routes.PROXIED, gate=conventions.routes.Gate.SESSION),
        conventions.routes.Route('photos', lan=conventions.routes.REWRITE),
        conventions.routes.Route(
            'photos', internet=conventions.routes.PROXIED, zones=(conventions.ZONE_PRIMARY, 'unlimitedcodeworks.xyz')
        ),
    ):
        assert _clients_served_otherwise([_client()], {'immich': conventions.routes.Exposure(routes=(row,))}, {}) == [
            'immich'
        ]


def _repeated_client_names(clients: Iterable[conventions.sso.Client | conventions.sso.Connector]) -> list[str]:
    names = [client.name for client in clients]
    return sorted({name for name in names if names.count(name) > 1})


def test_clients_are_unique_by_name() -> None:
    """The portal names a client's policy and its claims after the client, so two of one name share both."""
    assert _repeated_client_names(conventions.sso.CLIENTS) == []
    assert _repeated_client_names([_client(), _client('photos-two')]) == ['immich']
    # A connector's policy is named after it as a client's is, so the two
    # censuses share the names.
    assert _repeated_client_names([*conventions.sso.CLIENTS, *conventions.sso.CONNECTORS]) == []
    assert _repeated_client_names([_client(), _connector(name='immich')]) == ['immich']


def _vhost(label: str) -> conventions.gateway.LegacyVhost:
    """A legacy vhost under `label`, whose upstream no case here reads."""
    return conventions.gateway.LegacyVhost(
        label=label,
        upstream=conventions.gateway.PlainUpstream(host='upstream.example.test', port=8096),
    )


def test_a_clients_redirect_addresses_are_its_paths_under_each_name_it_is_served_at_then_its_native_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The derivation the portal registers, against literals, over a vhost census of the case's own.

    A legacy application signs in through the portal from Wave A1's cut, on
    every name it is still served at, so the legacy LAN name the gateway's
    proxy serves under the client's label is registered too, and a vhost of
    another label adds nothing.
    """
    client = conventions.sso.Client(
        'jellyfin',
        'tube',
        ('/sso/a', '/sso/b'),
        policy=(conventions.sso.Grant('users', conventions.sso.Factor.ONE),),
        token_endpoint_auth=conventions.sso.TokenEndpointAuth.POST,
        scopes=(conventions.sso.Scope.OPENID,),
        native=('app.jellyfin:///callback',),
    )

    monkeypatch.setattr(conventions.gateway, 'LEGACY_VHOSTS', (_vhost('bt'), _vhost('tube')))
    assert conventions.sso.redirect_uris(client) == (
        'https://tube.unlimited-code.works/sso/a',
        'https://tube.unlimited-code.works/sso/b',
        'https://tube.lan.ucw.phd/sso/a',
        'https://tube.lan.ucw.phd/sso/b',
        'app.jellyfin:///callback',
    )
    monkeypatch.setattr(conventions.gateway, 'LEGACY_VHOSTS', (_vhost('bt'),))
    assert conventions.sso.redirect_uris(client) == (
        'https://tube.unlimited-code.works/sso/a',
        'https://tube.unlimited-code.works/sso/b',
        'app.jellyfin:///callback',
    )
    monkeypatch.setattr(conventions.gateway, 'LEGACY_VHOSTS', ())
    assert conventions.sso.redirect_uris(_client()) == ('https://photos.unlimited-code.works/auth/login',)


def _built(**fields: Any) -> Callable[[], conventions.sso.Client]:
    """`_client()` built again with the fields given replaced, which runs the checks a client is built under."""
    return lambda: dataclasses.replace(_client(), **fields)


#: What a client cannot say, each built the way the census would write it, and
#: a client beside it that differs in the one respect and is accepted.
SSO_REFUSED: dict[str, tuple[Callable[[], object], Callable[[], object]]] = {
    'a client with no name': (_built(name=''), _built(name='immich')),
    'a client with no host': (_built(host=''), _built(host='photos')),
    'a client with no redirect path': (_built(paths=()), _built(paths=('/',))),
    'a redirect path off the root': (_built(paths=('auth/login',)), _built(paths=('/auth/login',))),
    'a client that grants no group': (
        _built(policy=()),
        _built(policy=(conventions.sso.Grant('users', conventions.sso.Factor.ONE),)),
    ),
    'a grant to no group': (
        lambda: conventions.sso.Grant('', conventions.sso.Factor.TWO),
        lambda: conventions.sso.Grant('admins', conventions.sso.Factor.TWO),
    ),
    'a group granted twice': (
        _built(
            policy=(
                conventions.sso.Grant('users', conventions.sso.Factor.TWO),
                conventions.sso.Grant('users', conventions.sso.Factor.ONE),
            )
        ),
        _built(
            policy=(
                conventions.sso.Grant('users', conventions.sso.Factor.TWO),
                conventions.sso.Grant('admins', conventions.sso.Factor.ONE),
            )
        ),
    ),
    'a client that does not ask for openid': (
        _built(scopes=(conventions.sso.Scope.PROFILE,)),
        _built(scopes=(conventions.sso.Scope.PROFILE, conventions.sso.Scope.OPENID)),
    ),
    'a claim read under a scope not asked for': (
        _built(
            scopes=(conventions.sso.Scope.OPENID, conventions.sso.Scope.PROFILE),
            id_token=(conventions.sso.Claim.NAME, conventions.sso.Claim.EMAIL),
        ),
        _built(
            scopes=(conventions.sso.Scope.OPENID, conventions.sso.Scope.PROFILE, conventions.sso.Scope.EMAIL),
            id_token=(conventions.sso.Claim.NAME, conventions.sso.Claim.EMAIL),
        ),
    ),
    'a native redirect under a web scheme': (
        _built(native=('https://photos.unlimited-code.works/callback',)),
        _built(native=('app.immich:///oauth-callback',)),
    ),
    'a native redirect under no scheme': (
        _built(native=('/oauth-callback',)),
        _built(native=('app.immich:///oauth-callback',)),
    ),
}


def _connector(**fields: Any) -> conventions.sso.Connector:
    """A connector that builds, with the fields given replaced."""
    connector = conventions.sso.Connector(
        'claude',
        'memhub',
        redirects=('https://vendor.example/callback',),
        policy=(conventions.sso.Grant('memory-users', conventions.sso.Factor.TWO),),
        token_endpoint_auth=conventions.sso.TokenEndpointAuth.POST,
    )
    return dataclasses.replace(connector, **fields)


def _connected(**fields: Any) -> Callable[[], conventions.sso.Connector]:
    """`_connector` with the fields given, not built yet."""
    return lambda: _connector(**fields)


def _sent_back_to(address: str) -> Callable[[], conventions.sso.Connector]:
    return _connected(redirects=(address,))


#: What a connector cannot say, beside one that differs in that respect alone
#: and is accepted, as `SSO_REFUSED` is of a client. The accepted half of a
#: redirect address is the one `_connector` has.
CONNECTOR_REFUSED: dict[str, tuple[Callable[[], object], Callable[[], object]]] = {
    'no name': (_connected(name=''), _connected(name='claude')),
    'a name no identifier is spelled as': (_connected(name='Claude Code'), _connected(name='claude-code')),
    'a name longer than a client identifier': (_connected(name='a' * 101), _connected(name='a' * 100)),
    "the name of the portal's refusing policy": (_connected(name='deny'), _connected(name='deny-one')),
    'no resource server': (_connected(resource=''), _connected(resource='memhub')),
    'no redirect address': (_connected(redirects=()), _connected(redirects=conventions.sso.Redirects.SEALED)),
    'a redirect address twice': (
        _connected(redirects=('https://vendor.example/callback',) * 2),
        _connected(redirects=('https://vendor.example/callback', 'https://vendor.example/other')),
    ),
    'no group': (_connected(policy=()), _connected()),
    'a group twice': (
        _connected(
            policy=(
                conventions.sso.Grant('memory-users', conventions.sso.Factor.TWO),
                conventions.sso.Grant('memory-users', conventions.sso.Factor.ONE),
            )
        ),
        _connected(
            policy=(
                conventions.sso.Grant('memory-users', conventions.sso.Factor.TWO),
                conventions.sso.Grant('admins', conventions.sso.Factor.ONE),
            )
        ),
    ),
    'a redirect in the clear': (_sent_back_to('http://vendor.example/callback'), _connected()),
    'a redirect that is a path': (_sent_back_to('/callback'), _connected()),
    'a redirect with no host': (_sent_back_to('https:///callback'), _connected()),
    'a redirect still percent-encoded': (_sent_back_to('https%3A%2F%2Fvendor.example%2Fcallback'), _connected()),
    'a redirect that is no address': (_sent_back_to('https://vendor.example:port/callback'), _connected()),
    'a redirect that holds a line break': (_sent_back_to('https://vendor.example/call\nback'), _connected()),
    'a redirect with a user': (_sent_back_to('https://someone@vendor.example/callback'), _connected()),
    'a redirect with a fragment': (_sent_back_to('https://vendor.example/callback#'), _connected()),
    'a redirect in a zone of the installation': (
        _sent_back_to('https://photos.unlimited-code.works/callback'),
        _sent_back_to('https://not-unlimited-code.works/callback'),
    ),
    'a redirect at the apex of a zone, spelled another way': (
        _sent_back_to('https://UCW.phd./callback'),
        _connected(),
    ),
}


@pytest.mark.parametrize('case', list(CONNECTOR_REFUSED))
def test_what_a_connector_cannot_say_is_refused_where_it_is_built(case: str) -> None:
    """The census does not load while it holds one, so the portal is handed no registration it cannot make."""
    refused, accepted = CONNECTOR_REFUSED[case]

    _ = accepted()
    with pytest.raises(ValueError):
        _ = refused()


def _connectors_with_no_audience(
    connectors: Iterable[conventions.sso.Connector], exposures: Mapping[str, conventions.routes.Exposure]
) -> list[str]:
    """Every connector whose resource server is in the census at a route it cannot be called at (`conventions.sso.resource_row`)."""
    refused: list[str] = []
    for connector in connectors:
        if (exposure := exposures.get(connector.resource)) is None:
            continue
        try:
            _ = conventions.sso.audience(exposure)
        except ValueError:
            refused.append(connector.name)
    return refused


def test_every_connectors_resource_server_is_an_ungated_route_on_internet_in_the_primary_zone_alone() -> None:
    """A connector's caller holds a token and no portal session, so a gate in front of its resource server refuses every call."""
    gated = conventions.routes.Exposure(
        routes=(
            conventions.routes.Route(
                'memory', internet=conventions.routes.PROXIED, gate=conventions.routes.Gate.SESSION
            ),
        )
    )
    served = conventions.routes.Exposure(
        routes=(conventions.routes.Route('memory', internet=conventions.routes.PROXIED),)
    )

    assert _connectors_with_no_audience(conventions.sso.CONNECTORS, conventions.routes.EXPOSURES) == []
    assert _connectors_with_no_audience([_connector()], {'memhub': served}) == []
    # An application the census does not hold yet asks nothing of its callers.
    assert _connectors_with_no_audience([_connector()], {'other': gated}) == []
    assert _connectors_with_no_audience([_connector()], {'memhub': gated}) == ['claude']


@pytest.mark.parametrize('case', list(SSO_REFUSED))
def test_what_a_client_cannot_say_is_refused_where_it_is_built(case: str) -> None:
    """The census does not load while it holds one, so neither the portal nor an application is handed one."""
    refused, accepted = SSO_REFUSED[case]

    _ = accepted()
    with pytest.raises(ValueError):
        _ = refused()


# --------------------------------------------------------------------------
# The forge census.
# --------------------------------------------------------------------------
# The `github` program declares from this table and the `credentials` command
# pushes secrets into what it names, so neither can disagree with it: both read
# it. What can is the workflow files and the composite actions their steps
# call. They spell labels, logins and the Environment a job deploys into as
# literals no import reaches, so a census that stopped carrying one of those
# leaves a condition that is never true or a job GitHub refuses to start -- and
# the cases below are that seam and nothing else.

ROOT = Path(__file__).parent.parent


#: How a step names an action in this repository rather than one on the
#: marketplace, and how a job names a reusable workflow in it: a path from
#: the repository root, in either spelling GitHub accepts. What it names is a
#: directory, whose action is its `action.yml` or `action.yaml`, or a
#: reusable workflow's file, which carries one of those suffixes itself --
#: GitHub confines those to `.github/workflows/`, so the file is one the
#: censuses read wherever it is a workflow at all.
LOCAL_ACTION_IN_A_STEP = re.compile(r'^[ \t-]*uses:[ \t]*[\'"]?(?:\./|\$/)([^\s\'"#]+)', re.MULTILINE)


def test_every_local_action_a_step_uses_is_one_the_censuses_read() -> None:
    """What closes the set the censuses read under `uses:`, and the only thing that does.

    `workflows_and_actions` globs one directory of actions, and nothing in
    GitHub holds actions to that directory: a step may name any directory in
    the repository, and a composite action's own steps may name another. A
    condition in an action outside the glob would pass every census here
    exactly as one in `.github/actions/` did before the glob reached it. So
    every local `uses:` in every file the censuses read is resolved, and the
    file it lands on has to be one they read too -- which turns the glob from
    a directory someone chose into the whole of what a workflow runs out of
    this repository. A job's `uses:` of a reusable workflow resolves the same
    way; GitHub already holds those to `.github/workflows/`, so that half
    closes nothing and only checks the glob's spelling reached the file.
    """
    read = set(workflows_and_actions())
    reached: set[Path] = set()
    unread: list[str] = []
    for path in sorted(read):
        for target in LOCAL_ACTION_IN_A_STEP.findall(path.read_text()):
            if target.endswith(('.yml', '.yaml')):
                candidates = [ROOT / target]
                absent = 'which does not exist'
            else:
                candidates = [ROOT / target / name for name in ('action.yml', 'action.yaml')]
                absent = 'where no action file exists'
            found = [candidate for candidate in candidates if candidate.is_file()]
            if not found:
                unread.append(f'{github_name(path)} uses {target}, {absent}')
            elif found[0] not in read:
                unread.append(f'{github_name(path)} uses {found[0].relative_to(ROOT)}, which no census reads')
            else:
                reached.add(found[0])

    # The jobs that reach a device join the overlay through this action first
    # (ci.md §2), so a pattern that stopped matching `uses:` lines would be
    # silent about the one every apply runs.
    assert GITHUB / 'actions' / 'zerotier' / 'action.yml' in reached
    assert not unread, f'a `uses:` reaches a file the censuses do not read: {unread}'


#: How a workflow condition names a label on the pull request it is running
#: for, which is the only way any of them reads a label.
LABEL_IN_A_CONDITION = re.compile(r"pull_request\.labels\.\*\.name,\s*'([^']+)'")

#: How a workflow compares who is behind the event against a login: one of the
#: contexts that carries one -- `github.actor`, `github.triggering_actor`, a
#: `user.login`, a `sender.login` -- either way round the comparison is
#: written. `!=` is matched as well as `==`, because a login misspelled in a
#: negative test fails *open*, which is the worse of the two directions to
#: leave unpinned. Two groups, one per way round, so a match carries the login
#: in whichever of them is not empty.
AUTHOR_IN_A_CONDITION = re.compile(
    r"\.(?:\w+_)?(?:actor|login)\s*[=!]=\s*'([^']+)'|'([^']+)'\s*[=!]=\s*[\w.]*(?:actor|login)\b"
)

#: How a workflow reads a repository variable: the `vars` context, in either
#: of the two spellings GitHub's expression syntax accepts for a property.
#: Two groups, one per spelling, so a match carries the name in whichever of
#: them is not empty. Matched wherever it is written -- an input, an `env:`
#: line, a condition -- because a variable read anywhere and set nowhere is
#: an empty string at that place, and the step that receives it fails on its
#: own terms rather than reporting the absence.
VARIABLE_IN_A_WORKFLOW = re.compile(r"""\bvars\.([A-Za-z_][A-Za-z0-9_]*)|\bvars\[\s*['"]([^'"]+)['"]\s*\]""")

#: The Environment a job deploys into, as a workflow writes it out. The matrix
#: forms (`environment: ${{ matrix.stack }}`) name a value assembled elsewhere
#: and are skipped by the shape of this pattern: what it reaches is the
#: Environment spelled in the file, which is how the deploy chain and the drift
#: runs spell every one of theirs.
ENVIRONMENT_IN_A_JOB = re.compile(r'^[ \t]*environment:(?:[ \t]*|\s+name:[ \t]*)([a-z0-9-]+)[ \t]*$', re.MULTILINE)


def test_every_environment_a_workflow_deploys_into_is_one_the_census_carries() -> None:
    """An Environment a workflow names and the census does not is a job that cannot start.

    GitHub refuses to run a job whose Environment does not exist, so a row
    renamed in the census strands the deploy chain at the step that still names
    the old one -- and the failure arrives on a merge to main rather than on
    the pull request that caused it. The workflow files are what makes this
    checkable at all: they are text no import reaches, so what they name and
    what the census carries are two sources that can disagree.
    """
    declared = {
        environment.name for repository in conventions.forge.REPOSITORIES for environment in repository.environments
    }
    read = {name for path in workflows_and_actions() for name in ENVIRONMENT_IN_A_JOB.findall(path.read_text())}

    # The gated apply is the Environment whose credentials can root the gateway
    # (ci.md §3), so a scan that stopped reaching the chain would be silent
    # about the one it matters most for.
    assert 'physical' in read
    assert read <= declared, f'deployed into by a workflow and declared nowhere: {sorted(read - declared)}'


def test_every_label_a_workflow_branches_on_is_one_the_census_carries() -> None:
    """A label a workflow reads and nothing declares fails in the quietest way there is.

    The condition is simply never true, so the behavior it guards is
    unavailable at the moment somebody needs it and nothing anywhere reports
    that. Reading the workflows, and the actions their steps call, is what
    keeps the census from being shorter than what they depend on.
    """
    declared = {label.name for repository in conventions.forge.REPOSITORIES for label in repository.labels}
    read = {label for path in workflows_and_actions() for label in LABEL_IN_A_CONDITION.findall(path.read_text())}

    # `expect-changes` stands noop-automerge down altogether (ci.md §3). A
    # census that lost it would leave a live condition pointing at a label no
    # pull request can carry, and that one fails open: the escape hatch is what
    # stops a deliberate change from merging on a proof it was never going to
    # pass.
    assert 'expect-changes' in read
    assert read <= declared, f'read by a workflow and declared nowhere: {sorted(read - declared)}'


def test_every_variable_a_workflow_reads_is_one_the_census_declares_for_this_repository() -> None:
    """A variable a workflow reads and nothing declares is a step that fails on an empty string.

    `sdk-regenerate.yml` hands `vars.DISPATCH_APP_CLIENT_ID` to the action
    that mints the dispatch App's token, and an unset variable reaches it as
    an empty client id: the mint fails, the run is red, and nothing says the
    variable was the cause. The forge declares every variable from the census
    (`components/forge`), so what this holds is the other side of that seam:
    the workflows are text no import reaches, and a variable they read that
    the census stopped carrying is caught here rather than on the next run.

    Held to **this** repository's row alone, unlike the label case, which
    pools every repository's labels: a variable is set on one repository, and
    every file under `.github/workflows/` here is `kluster`'s. One direction
    only, as the label case is: a declared variable no workflow reads is a
    value nothing consumes, not a failure.
    """
    declared = {variable.name for variable in conventions.forge.DEPLOYMENT.variables}
    read = {
        (github_name(path), name)
        for path in workflows_and_actions()
        for match in VARIABLE_IN_A_WORKFLOW.findall(path.read_text())
        for name in match
        if name
    }

    # The client id is the one variable the mint needs, and the mint runs
    # before anything is regenerated (ci.md §3): a scan that stopped reaching
    # it would be silent about the one read this case exists for.
    assert ('workflows/sdk-regenerate.yml', 'DISPATCH_APP_CLIENT_ID') in read
    undeclared = sorted(f'{file} reads vars.{name}' for file, name in read if name not in declared)
    assert undeclared == [], (
        f'read by a workflow and declared for {conventions.forge.DEPLOYMENT.name} nowhere: {undeclared}'
    )


#: The `repositories:` a mint asks for when it names the repository its run is
#: in, the way `sdk-regenerate.yml` does; absent, the action asks for the same.
THIS_REPOSITORY = re.compile(r'^\$\{\{\s*github\.event\.repository\.name\s*\}\}$')


def _mints() -> dict[str, dict[str, object]]:
    """Every `actions/create-github-app-token` step here, as `<file>: <job> #<n>`, by its `with:`."""
    found: dict[str, dict[str, object]] = {}
    for path in workflows_and_actions():
        if path.parent.name != 'workflows':
            continue
        for name, job in workflow_jobs(read_workflow(path), path.name).items():
            for position, entry in enumerate(cast('list[object]', job.get('steps', []))):
                step = mapping(entry, f'{path.name} job {name} step {position}')
                if str(step.get('uses', '')).startswith('actions/create-github-app-token@'):
                    found[f'{path.name}: {name} #{position}'] = mapping(step.get('with'), f'{path.name}: {name} mint')
    return found


def test_every_mint_here_names_an_app_installed_on_each_repository_it_mints_for() -> None:
    """A mint asked for a repository the App is not installed on fails at the mint.

    `actions/create-github-app-token` resolves the App's installation on the
    repositories it is asked for, so the App a mint's client id names has to
    be installed on each of them. The client id is a variable of the
    repository the workflow runs in, and the installation is a field of the
    repository the token acts on: one row where a run pushes to its own
    repository (`sdk-regenerate.yml`), two where it acts on another
    (`alert.yml`, and the ops repository's drift trigger, whose mint this
    repository cannot read). The installation itself is console state nothing
    here declares (framework/github.md §4), so this is where the relation is
    held, for every mint this repository's workflows make.
    """
    apps = {app.client_id: app for repository in conventions.forge.REPOSITORIES for app in repository.apps}
    values = {variable.name: variable.value for variable in conventions.forge.DEPLOYMENT.variables}
    by_name = {repository.name: repository for repository in conventions.forge.REPOSITORIES}

    mints = _mints()
    # Both of the repositories a mint here acts on are visited: a scan that
    # stopped reaching one would leave its relation unheld and the case green.
    assert {'sdk-regenerate.yml', 'alert.yml'} <= {where.split(':')[0] for where in mints}, sorted(mints)
    for where, mint in mints.items():
        variable = CLIENT_ID_VARIABLE.match(str(mint.get('client-id')))
        assert variable is not None, f'{where}: the client id is not read from a repository variable'
        assert variable.group(1) in values, (
            f'{where}: {variable.group(1)} is declared for {conventions.forge.DEPLOYMENT.name} nowhere'
        )
        app = apps.get(values[variable.group(1)])
        assert app is not None, f'{where}: the client id names an App the census installs nowhere'

        asked = str(mint.get('repositories', ''))
        targets = (
            [conventions.forge.DEPLOYMENT.name]
            if not asked or THIS_REPOSITORY.match(asked)
            else [name.strip() for name in re.split(r'[,\n]', asked) if name.strip()]
        )
        for target in targets:
            assert target in by_name, f'{where}: mints for {target}, which the census does not carry'
            assert app in by_name[target].apps, f'{where}: mints {app.slug} for {target}, which does not carry it'


def test_a_client_id_variable_names_an_app_the_census_installs() -> None:
    """A variable carrying an App's client id is spelled from an App the census records.

    The other side of the case above, for the variables of every repository,
    including the ops repository's, whose workflows this repository cannot
    read: a variable named for an App's client id whose value no installed App
    carries is a mint that fails on whatever repository it asks for.
    """
    installed = {app.client_id for repository in conventions.forge.REPOSITORIES for app in repository.apps}
    named = [
        (repository.name, variable)
        for repository in conventions.forge.REPOSITORIES
        for variable in repository.variables
        if variable.name.endswith('_APP_CLIENT_ID')
    ]

    # Both Apps' variables are reached: a census that lost them would leave
    # the loop over an empty list and the case green.
    assert {variable.name for _, variable in named} >= {
        conventions.forge.DISPATCH_APP_CLIENT_ID.name,
        conventions.forge.TRIGGER_APP_CLIENT_ID.name,
    }
    for repository, variable in named:
        assert variable.value in installed, f'{repository} hands {variable.name} for an App installed nowhere'


def test_every_login_a_workflow_compares_against_is_renovates() -> None:
    """A workflow that misspells the login it compares against has a route that never fires.

    Which is indistinguishable from a route nobody has needed yet, so nothing
    reports it. The condition this guards is `sdk-regenerate.yml`'s: a wrong
    login there skips the regeneration of the SDKs on renovate's recipe bump
    in silence. `conventions.forge.RENOVATE` is the login
    `kluster.scripts.noop_automerge` admits that same bump by, so the two
    routes one bump takes are held to one spelling.

    **What this reaches is a login written as a literal beside a comparison**,
    which is how every workflow here spells it. It is not a proof that no
    workflow can consult an identity any other way: an account's id, a
    `startsWith`, a login inside a `fromJSON` list, and a literal parked in
    `env:` and compared in the shell all read as ordinary text to it.
    """
    read = {
        (github_name(path), login)
        for path in workflows_and_actions()
        for match in AUTHOR_IN_A_CONDITION.findall(path.read_text())
        for login in match
        if login
    }

    # A condition rewritten into a form the scan does not reach would leave
    # the case below with nothing to compare.
    assert 'workflows/sdk-regenerate.yml' in {file for file, _ in read}
    strange = sorted(f'{file} compares against {login}' for file, login in read if login != conventions.forge.RENOVATE)
    assert strange == [], f"a login that is not renovate's: {strange}"


#: How a workflow step sets the author its commits carry: one literal in a
#: file no import reaches.
COMMIT_EMAIL_IN_A_STEP = re.compile(r"git config user\.email '([^']+)'")


def test_every_author_a_workflow_commits_as_is_one_renovate_ignores() -> None:
    """A commit a workflow makes onto a renovate branch must not take the branch away from renovate.

    Renovate leaves a branch alone once someone else has committed to it --
    no rebase, no move to a newer release -- unless the author is one
    `gitIgnoredAuthors` names. The regeneration workflow commits onto
    renovate's branches by design (ci.md §3), so the address it commits with
    and the address renovate ignores are two spellings of one decision, and a
    workflow that changed its author would silently strand every bump it
    finished.
    """
    ignored = set(renovate_config().get('gitIgnoredAuthors', []))
    committing = {
        (github_name(path), email)
        for path in workflows_and_actions()
        for email in COMMIT_EMAIL_IN_A_STEP.findall(path.read_text())
    }

    # The regeneration workflow is the one that commits onto a branch that is
    # not its own, so a pattern that stopped matching would be silent about
    # the one case this exists for.
    assert any(name == 'workflows/sdk-regenerate.yml' for name, _ in committing)
    stranded = sorted(f'{name} commits as {email}' for name, email in committing if email not in ignored)
    assert stranded == [], f'commits as an author renovate does not ignore: {stranded}'


def _every_setting(value: Any) -> Iterator[tuple[str, Any]]:
    """Each key a parsed JSON5 value sets at any depth, with what it sets it to."""
    if isinstance(value, dict):
        for key, inner in cast('Json5Object', value).items():
            yield key, inner
            yield from _every_setting(inner)
    elif isinstance(value, list):
        for inner in cast('list[Any]', value):
            yield from _every_setting(inner)


def _sets_a_release_age(key: str) -> bool:
    """Whether `key` sets an age or how an unaged release is treated."""
    return key.startswith('minimumReleaseAge')


def _sets_a_mise_release_age(key: str) -> bool:
    """Whether `key` of a mise configuration sets an age, or takes one off, in any spelling mise reads.

    The setting and a pin's option share a name, which a pin's key can also
    carry in brackets, `minimum_release_age_excludes` and the environment's
    variable hold it, and `install_before` is its earlier name.
    """
    return any(name in key.lower() for name in ('minimum_release_age', 'install_before'))


#: The data sources of the routes whose artifact the cluster only pulls:
#: container images, by tag and by digest, and Helm charts. Every other route
#: is one CI executes with credentials in reach, or travels in one pull
#: request with one that is, and waits out the age.
PULLED_BY_THE_CLUSTER = frozenset({'docker', 'helm'})

#: Where a route names its data source: a custom manager's template or a
#: rule's override in `renovate.json5`, and a `# renovate:` hint above a
#: build-arg pin in `docker/*.conf`. The built-in managers name none; the two
#: whose data source is fixed are added by name, `pep621`'s `pypi` and the
#: actions' `github-tags`.
DATASOURCE_KEYS_IN_RENOVATE = frozenset({'datasourceTemplate', 'overrideDatasource'})
DATASOURCE_IN_A_CONF = re.compile(r'^# renovate: datasource=(\S+)', re.MULTILINE)
DATASOURCES_OF_BUILT_IN_MANAGERS = frozenset({'pypi', 'github-tags'})


def test_every_route_ci_executes_waits_out_one_release_age_and_no_image_does() -> None:
    """A route waits out the release age when CI executes its release; one the cluster only pulls does not.

    The age is set once, at the top level, so a route waits unless a rule
    says otherwise, and exactly one rule does: it takes the age off the
    images and charts, by data source, and names nothing else. A second rule
    touching the age -- a shorter wait, `null` on a route CI runs, or unaged
    releases let through by `minimumReleaseAgeBehaviour` -- would exempt a
    CI-executed route with nothing to show for it: renovate reads its
    configuration from the default branch, so the first sign would be a
    release a day old running in a job that holds the stack secrets. Lock
    file maintenance is not renovate's to age, since uv and mise resolve it,
    so uv's own `exclude-newer`, and mise's own `minimum_release_age` for the
    conda entries it solves, are held to the same duration. mise reads an
    age from more places than its setting, and a pin's own option wins over
    it, so that setting is the one key of any mise configuration that sets
    one.
    """
    config = renovate_config()
    uv = cast('dict[str, dict[str, object]]', tomllib.loads((ROOT / 'pyproject.toml').read_text())['tool'])['uv']
    mise = cast('dict[str, object]', tomllib.loads((ROOT / 'mise.toml').read_text()).get('settings', {}))

    age = config.get('minimumReleaseAge')
    assert age is not None, 'renovate.json5 sets no top-level release age; every route CI executes waits out one'
    exempting = [rule for rule in config['packageRules'] if any(map(_sets_a_release_age, rule))]
    assert len(exempting) == 1, f'{len(exempting)} rules set a release age; one takes it off the images, and no other'
    (rule,) = exempting
    assert len([key for key, _ in _every_setting(config) if _sets_a_release_age(key)]) == 2, (
        'a release-age key sits outside the top level and the one rule'
    )
    assert 'minimumReleaseAge' in rule and rule['minimumReleaseAge'] is None, (
        'the rule sets an age rather than taking it off'
    )
    assert set(rule) == {'matchDatasources', 'minimumReleaseAge'}, (
        'the exemption narrows or widens by something other than data source'
    )
    exempt = set(rule['matchDatasources'])

    routes = (
        {value for key, value in _every_setting(config) if key in DATASOURCE_KEYS_IN_RENOVATE}
        | {
            found
            for path in sorted((ROOT / 'docker').glob('*.conf'))
            for found in DATASOURCE_IN_A_CONF.findall(path.read_text())
        }
        | DATASOURCES_OF_BUILT_IN_MANAGERS
    )
    # Not vacuous: routes of both classes are read today.
    assert routes & PULLED_BY_THE_CLUSTER
    assert routes - PULLED_BY_THE_CLUSTER
    unaged = sorted(source for source in routes - PULLED_BY_THE_CLUSTER if source in exempt)
    assert unaged == [], f'routes CI executes with the release age taken off: {unaged}'
    aged = sorted(source for source in PULLED_BY_THE_CLUSTER if source not in exempt)
    assert aged == [], f'routes the cluster only pulls that wait out the release age: {aged}'
    assert exempt <= PULLED_BY_THE_CLUSTER, (
        f'the exemption names a data source no image or chart is read from: {sorted(exempt - PULLED_BY_THE_CLUSTER)}'
    )

    assert uv.get('exclude-newer') == age, (
        "pyproject.toml's [tool.uv] exclude-newer is not renovate's minimumReleaseAge"
    )
    assert mise.get('minimum_release_age') == age, (
        "mise.toml's [settings] minimum_release_age is not renovate's minimumReleaseAge"
    )
    aging = [
        f'{path.name}: {key}'
        for path in sorted(ROOT.glob('mise*.toml'))
        if '.local.' not in path.name
        for key, _ in _every_setting(tomllib.loads(path.read_text()))
        if _sets_a_mise_release_age(key)
    ]
    assert aging == ['mise.toml: minimum_release_age'], f'a second key sets the age of what mise solves: {aging}'


#: How a step points a `pulumi` command at one stack: the flag in both of its
#: spellings, since `-s` and `--stack` are the same flag and a census that knew
#: only the long one would be blind to the short -- the short one alone or at
#: the end of a cluster of short flags (`-ys`), its value after a space, an `=`
#: or nothing; and `stack select`, which points every later command in the
#: step there, with any flags it carries ahead of the name. The name is bare or
#: quoted, and read as its last segment, so a fully qualified
#: `<organization>/<project>/<stack>` is the stack it ends in.
#:
#: The cluster ends at its **first** `s`, as the CLI's flag parser reads it:
#: `-sstate-backend` is `-s state-backend`. A greedy cluster would end at the
#: last `s` it could and read the stack as `tate-backend`.
PULUMI_STACK_NAMED = re.compile(
    r"""(?:--stack(?:=|\s+)|(?<![\w-])-[A-Za-z]*?s(?:=|\s*)|\bstack\s+select\s+(?:--?[\w-]+\s+)*)['"]?(?:[\w.-]+/)*([\w.-]+)"""
)

#: How a step runs the `operator-stack` driver, however it is started (`uv run
#: operator-stack`, `mise x uv -- uv run operator-stack`, the entry point
#: bare): the driver's first argument is the stack, so the word after its name
#: is what it points at.
OPERATOR_STACK_RUN = re.compile(r"""\boperator-stack\s+['"]?([\w.-]+)""")


def _operator_stack_named(text: str, operator: set[str]) -> list[str]:
    """Every place `text` points a command at a stack in `operator`, as `text` spells it.

    The flag and `stack select` are read only in a file that runs `pulumi` at
    all, because `-s` means something else to half the tools a workflow calls.
    The driver is read everywhere: its first argument is the whole of what
    points it at the stack. A `mise` task that reaches one is not a spelling
    this has to know, because no task may (`tests/test_mise_env.py`).
    """
    named = [match.group(0) for match in OPERATOR_STACK_RUN.finditer(text) if match.group(1) in operator]
    if 'pulumi' in text:
        named += [match.group(0) for match in PULUMI_STACK_NAMED.finditer(text) if match.group(1) in operator]
    return named


#: Every spelling the census has to catch, with `{stack}` for an operator
#: stack.
POINTED_AT = (
    'pulumi preview --stack {stack}',
    'pulumi preview --stack={stack}',
    "pulumi preview --stack '{stack}'",
    'pulumi preview --stack "{stack}"',
    'pulumi up -s {stack} --yes',
    "pulumi up -s '{stack}'",
    'pulumi stack select {stack}',
    'pulumi stack select --create {stack}',
    'pulumi up -s{stack}',
    'pulumi up -s={stack}',
    'pulumi up -ys {stack}',
    'pulumi preview --stack organization/kluster/{stack}',
    'operator-stack {stack} plan',
    'uv run operator-stack {stack} up --yes',
    "mise x uv -- uv run operator-stack '{stack}' pulumi config get key",
)

#: What the census must stay silent on: other stacks, the driver's own command
#: words, an expression, and the word itself where it is not a stack.
NOT_POINTED_AT = (
    'pulumi preview --stack physical --diff',
    'mise x -- pulumi up --stack apps --yes',
    'pulumi stack select dns',
    'mise run lint',
    'operator-stack --help',
    'mise x -- pulumi preview --stack ${{{{ matrix.stack }}}}',
    'git push https://x-access-token@{stack}.com/${{{{ {stack}.repository }}}}',
    'curl -s https://api.{stack}.com/repos',
    'ssh -s {stack} sftp',
)


def test_the_census_of_stacks_named_catches_every_spelling_and_nothing_else() -> None:
    """The census's positive control, and its negative one.

    A census that reads a workflow and finds nothing is only evidence if it
    would have found the thing it looks for, so each spelling a step could
    point a command at an operator stack with is shown to it, and so is each
    near miss it must let pass. The expression is among the near misses on
    purpose: the census does not catch it, and the case below says what does.
    """
    operator = set(conventions.OPERATOR_STACKS)
    assert operator, 'no operator stack in the census, so the spellings test nothing'

    for stack in sorted(operator):
        for spelling in POINTED_AT:
            line = spelling.format(stack=stack)
            assert _operator_stack_named(line, operator), f'the census misses {line!r}'
        for spelling in NOT_POINTED_AT:
            line = spelling.format(stack=stack)
            assert not _operator_stack_named(line, operator), f'the census fires on {line!r}'


def test_no_workflow_points_a_command_at_an_operator_stack() -> None:
    """The stacks CI may not run, held against what CI actually contains.

    Which stacks those are is the operator-stack census
    (`conventions.identity.OPERATOR_STACKS`), read rather than restated here.
    What keeps the forge's admin token out of CI is not that the token is hard
    to reach -- it is a config secret in a committed file like any other -- but
    that its stack is encrypted under a passphrase no Environment holds *and*
    that no job names it. Either alone is one accident from gone, so both are
    held: this case, and the slot map's own (`tests/test_slots.py`).

    A `preview` would be as bad as an `up`. Reading that stack's config at all
    means holding its passphrase, and a workflow that held it would have it in
    an Environment -- which is the partition being defended (ci.md §3).

    **This census reads literal names**, in the spellings the case above shows
    it, so a stack named through an expression -- `--stack ${{ matrix.stack }}`,
    with the name added to a matrix list -- passes it. Widening it to the text
    is impractical rather than merely unwritten: every workflow says `github`
    many times over through `${{ github.* }}`, so a census over the word would
    be noise. What catches that spelling is the other half of the pair, and it
    catches it at run time rather than at review time: the job's Environment
    holds the stack passphrase alone, so the run dies `error: incorrect
    passphrase` with nothing of that stack's config in reach. This case is the
    cheap, early half of a guard whose expensive half cannot be evaded.
    """
    operator = set(conventions.OPERATOR_STACKS)
    named = [
        f'{github_name(path)}: {spelling}'
        for path in workflows_and_actions()
        for spelling in _operator_stack_named(path.read_text(), operator)
    ]

    assert named == [], f'a workflow runs a command against an operator stack: {named}'


# --------------------------------------------------------------------------
# The alert census and its producer.
# --------------------------------------------------------------------------
# `conventions.alert` is the census every alert is spelled from. The cluster's
# rules read `Tier` and `Citation` from it at run time
# (`components.monitoring.rules`), and the producer's step builds the alert's
# issue from it (`kluster.scripts.alert`). What no import reaches is the
# workflow around that step. So what holds the convention on this side is the
# cases below -- the producer's inputs and what its step is handed against the
# census, the step's own source and what it writes, every workflow that runs
# on `main` against the rule for calling it, and the credential it mints with
# against the register's map and the forge.

#: The reusable workflow every alert in CI goes through, as a caller's
#: `uses:` names it.
PRODUCER = GITHUB / 'workflows' / 'alert.yml'
PRODUCER_USES = './.github/workflows/alert.yml'

#: The triggers that do **not** run a workflow on `main` outside a pull
#: request: a pull request's own, and being called by another workflow -- a
#: called workflow runs as a job of its caller, whose `alert` sees its failure,
#: and the producer is one. Every other trigger does -- `push` and
#: `workflow_dispatch` today, and `repository_dispatch`, `workflow_run`,
#: `release` or `merge_group` the day one is added -- so the rule is read as
#: the complement of this set rather than as a list of the ones that count.
NOT_ON_MAIN = frozenset({'pull_request', 'workflow_call'})

#: The one condition every `alert` job is written with (framework/ci.md §3):
#: after every needed job, whatever its result; never for a pull request; and
#: only when one of them failed, or read `abandoned`, which GitHub gives a job
#: no runner took though its documentation does not list it. Compared whole,
#: whitespace folded, because a condition that merely contains these words can
#: mean their opposite -- `!contains(...)`, or `always() || ...`.
ALERT_CONDITION = (
    "always() && github.event_name != 'pull_request' "
    "&& (contains(needs.*.result, 'failure') || contains(needs.*.result, 'abandoned'))"
)

#: What a job's own bound holds beyond its steps' bounds: the runner's *Set up
#: job* and *Complete job*, which run under no step's bound (framework/ci.md
#: §3).
RUNNER_PHASES_MINUTES = 5

#: How the write step's `env:` fills a variable from an input
#: (`TIER: ${{ inputs.tier }}`).
INPUT_IN_ENV = re.compile(r'^\$\{\{\s*inputs\.(\w+)\s*\}\}$')
#: A secret as an expression reads it; the names a reusable workflow declares
#: may carry hyphens, which repository secret names cannot.
SECRET_IN_AN_EXPRESSION = re.compile(r'\bsecrets\.([A-Za-z0-9_-]+)')
#: A repository variable as the mint's `client-id` reads it, whole.
CLIENT_ID_VARIABLE = re.compile(r'^\$\{\{\s*vars\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}$')
#: The permissions a mint asks for, as `actions/create-github-app-token`
#: spells them: one input per permission, and none at all means every
#: permission the installation has.
PERMISSION_INPUT = 'permission-'


def _needs(job: dict[str, object]) -> set[str]:
    needs = job.get('needs', [])
    return {needs} if isinstance(needs, str) else {str(need) for need in cast('list[object]', needs)}


def _workflows_running_on_main() -> dict[str, dict[str, object]]:
    return {
        path.name: workflow
        for path in workflows_and_actions()
        if path.parent.name == 'workflows' and workflow_triggers(workflow := read_workflow(path)) - NOT_ON_MAIN
    }


def _producer_callers() -> dict[str, dict[str, object]]:
    """Every job in every workflow that calls the producer, as `<file>: <job>`."""
    return {
        f'{path.name}: {name}': job
        for path in workflows_and_actions()
        if path.parent.name == 'workflows'
        for name, job in workflow_jobs(read_workflow(path), path.name).items()
        if job.get('uses') == PRODUCER_USES
    }


def _producer_step(uses: str | None) -> dict[str, object]:
    """The producer's one step whose `uses:` starts with `uses`, or its one `run:` step for `None`."""
    steps = [
        mapping(step, 'a step')
        for step in cast('list[object]', workflow_jobs(read_workflow(PRODUCER), 'alert.yml')['write'].get('steps'))
    ]
    found = [
        step
        for step in steps
        if (uses is None and 'run' in step) or (uses is not None and str(step.get('uses', '')).startswith(uses))
    ]
    assert len(found) == 1, f'the producer has {len(found)} steps of that kind'
    return found[0]


def _producer_call() -> dict[str, object]:
    """The producer's `on.workflow_call`: the inputs and the secrets it declares."""
    return mapping(mapping(workflow_on(read_workflow(PRODUCER)), 'on:').get('workflow_call'), 'workflow_call')


def test_every_workflow_that_runs_on_main_ends_in_the_alert_job() -> None:
    """A red run on `main` that raises no alert is one nobody hears about.

    Nothing stands between a merge and what runs after it, so a workflow that
    fails on `main` without calling the producer is silent in the way the
    alert discipline exists to prevent (cluster/architecture.md §4.3). The
    rule is written as a definition -- every workflow with a trigger other
    than `pull_request` and `workflow_call`, since a called workflow runs as a
    job of its caller, whose `alert` sees its failure -- so a workflow added
    later is held to it without anyone remembering to list it. Each such workflow ends in a job named
    `alert` that calls the producer, needs every other job of the workflow (a
    job it does not need is one whose failure it cannot see), and carries the
    one condition every caller writes, which stands it down for a pull request
    because a fork's run holds no secret to mint with and a pull request's
    failure is already on it.

    The condition raises on a job that failed and on one no runner took, and
    on neither a skipped job nor a cancelled one, which is how a superseded
    job ends. What is held here is that each workflow carries it as written.
    That GitHub gives a job no runner took the result `abandoned`, and that
    the condition then holds, only a live run shows.
    """
    running_on_main = _workflows_running_on_main()

    # A trigger read that stopped matching would empty the set and pass the
    # loop below on nothing. `drift` is in it by its one trigger,
    # `workflow_dispatch`, which a read of `push` alone would miss; `deploy`
    # is the merge chain, whose failure is the one a merge leaves silent.
    assert {'drift.yml', 'deploy.yml'} <= set(running_on_main)

    findings: list[str] = []
    for name, workflow in sorted(running_on_main.items()):
        jobs = workflow_jobs(workflow, name)
        alert = jobs.get('alert')
        if alert is None:
            findings.append(f'{name} has no `alert` job')
            continue
        if alert.get('uses') != PRODUCER_USES:
            findings.append(f'{name}: `alert` does not use {PRODUCER_USES}')
        if (missing := set(jobs) - {'alert'} - _needs(alert)) or _needs(alert) - set(jobs):
            findings.append(
                f'{name}: `alert` needs {sorted(_needs(alert))}, not every other job (missing {sorted(missing)})'
            )
        condition = ' '.join(str(alert.get('if', '')).split())
        if condition != ALERT_CONDITION:
            findings.append(f'{name}: `alert` is conditioned {condition!r}, not {ALERT_CONDITION!r}')

    assert findings == [], findings


def _alerting_job(jobs: dict[str, dict[str, object]]) -> str | None:
    """The job of a workflow that alerts: the one that needs every other job of it, `alert`.

    A job that needs nothing is not one, or the one job of a single-job
    workflow would be.
    """
    found = [name for name, job in jobs.items() if _needs(job) and _needs(job) == set(jobs) - {name}]
    return found[0] if len(found) == 1 else None


#: A `uses:` that names a path in this repository, in either spelling GitHub
#: accepts, as the path from the repository root; anything else names another
#: repository, whose file this suite cannot read.
LOCAL_USES = re.compile(r'^(?:\./|\$/)(.+)$')


def _local_path(uses: object) -> Path | None:
    """The file or directory a `uses:` names in this repository, or `None` for another repository's."""
    local = LOCAL_USES.match(str(uses))
    return ROOT / local.group(1) if local else None


def _jobs_an_alert_reads(findings: list[str]) -> dict[str, dict[str, object]]:
    """Every job that runs steps and whose result an alert reads, labeled by the path that reaches it.

    In a workflow that runs on `main`, that is every job but the one that
    alerts; a job there that calls a reusable workflow of this repository
    stands for that file's jobs, whose results are its own, so they are read
    in its place, through any call they make in turn and labeled
    `<caller>: <job> -> <file>: <job>`. A job that calls another repository's
    workflow cannot be read here, and is a finding by name. The alerting job
    is not followed: it is the alert, and the producer it calls is no job an
    alert reads. Nor is any other job that calls the producer, which writes
    an alert of its own rather than doing work an alert reports on.
    """
    jobs: dict[str, dict[str, object]] = {}

    def read(prefix: str, workflow_jobs_by_name: dict[str, dict[str, object]], alerting: str | None) -> None:
        for job_name, job in workflow_jobs_by_name.items():
            if job_name == alerting or job.get('uses') == PRODUCER_USES:
                continue
            where = f'{prefix}{job_name}'
            if 'uses' not in job:
                jobs[where] = job
                continue
            called = _local_path(job['uses'])
            if called is None or not called.is_file():
                findings.append(f'{where} calls {job["uses"]}, which is no workflow file of this repository')
                continue
            read(f'{where} -> {called.name}: ', workflow_jobs(read_workflow(called), called.name), None)

    for name, workflow in sorted(_workflows_running_on_main().items()):
        workflow_job_map = workflow_jobs(workflow, name)
        alerting = _alerting_job(workflow_job_map)
        assert alerting is not None, f'{name}: no single job needs every other job, so none alerts'
        read(f'{name}: ', workflow_job_map, alerting)
    return jobs


def _continue_on_error_inside(uses: object, label: str) -> list[str]:
    """Every step of the local composite action `uses` names, nested ones included, that sets `continue-on-error`.

    An inner step that times out is failed, and `continue-on-error` on it
    turns that into a pass the composite then reports, so the step that uses
    the action passes with its bound spent. An action of another repository
    cannot be read here; a local path that holds no action file is a finding.
    """
    directory = _local_path(uses)
    if directory is None:
        return []
    files = [path for path in (directory / 'action.yml', directory / 'action.yaml') if path.is_file()]
    if not files:
        return [f'{label}: {uses} holds no action file']
    action = read_workflow(files[0])
    runs = mapping(action.get('runs'), f'{github_name(files[0])} runs:')
    findings: list[str] = []
    for index, entry in enumerate(cast('list[object]', runs.get('steps', []))):
        step = mapping(entry, f'{github_name(files[0])} step {index}')
        inner = f'{label} -> {github_name(files[0])} step {step.get("name", step.get("uses", index))!r}'
        if 'continue-on-error' in step:
            findings.append(f'{inner} sets continue-on-error')
        if 'uses' in step:
            findings.extend(_continue_on_error_inside(step['uses'], inner))
    return findings


def test_every_step_of_a_job_an_alert_reads_is_bounded_inside_its_job() -> None:
    """A hung step fails by name, so the alert that reads `failure` fires for it.

    A job that exceeds its own `timeout-minutes` ends `cancelled`, and no alert
    condition reads `cancelled`, because a job superseded in its concurrency
    group ends the same way and must stay silent. A step that exceeds its own
    bound ends `failure` instead, and fails its job, so the alert fires
    (framework/ci.md §3). That holds only when every step of the job carries a
    bound and the step's bound fires before the job's: the job's bound is at
    least the sum of its steps' bounds, a `uses:` step counted twice because
    an action's `post` phase runs under the same bound, plus the runner's own
    phases. `continue-on-error` would turn a timed-out step into a pass, so no
    job an alert reads carries one -- on the job, on a step, or on a step of a
    local composite action a step uses.

    A `wait` step takes no bound, and needs none: it ends when the background
    steps it names have, each of which has its own. So it is exempt where
    every step it names is an earlier background step of its job. A failure in
    the background fails the job only at its `wait`, and no `run` step may
    stand before that one: until then the step in the background is still
    running, or has failed unread.

    Written as a definition -- every job that runs steps, in every workflow
    that runs on `main`, other than the one that alerts, with a call to a
    reusable workflow of this repository read through to that file's jobs
    (`_jobs_an_alert_reads`) -- so a job added later is held without anyone
    listing it. No step bound is checked against GitHub's six-hour ceiling
    here: a step's bound is at most its job's, which `test_workflow_shape`
    holds to that ceiling.
    """
    findings: list[str] = []
    jobs = _jobs_an_alert_reads(findings)

    # A read that stopped finding jobs or steps would pass the loop below on
    # nothing. The apply whose hang this is for is found by name.
    assert jobs, 'no job an alert reads was found'
    assert 'deploy.yml: up-physical' in jobs
    up_steps = [mapping(step, 'a step') for step in cast('list[object]', jobs['deploy.yml: up-physical']['steps'])]
    assert [step for step in up_steps if step.get('name') == 'Up'], 'deploy.yml: up-physical has no `Up` step'
    # The alerting job is the alert, not a job it reads, and the producer it
    # and every other caller call is not followed.
    assert not [where for where in jobs if 'alert.yml' in where], 'the producer was read as a job an alert reads'

    counted = 0
    for where, job in sorted(jobs.items()):
        if 'continue-on-error' in job:
            findings.append(f'{where} sets continue-on-error')
        room = 0
        running: set[str] = set()
        for index, entry in enumerate(cast('list[object]', job.get('steps', []))):
            step = mapping(entry, f'{where} step {index}')
            counted += 1
            label = f'{where} step {step.get("name", step.get("uses", index))!r}'
            if 'wait' in step and set(step) <= {'name', 'id', 'wait'}:
                named = step['wait']
                waited = {str(each) for each in (cast('list[object]', named) if isinstance(named, list) else [named])}
                if waited - running:
                    findings.append(f'{label} waits for {sorted(waited - running)}, no background step before it')
                running -= waited
                continue
            if 'run' in step and running:
                findings.append(f'{label} runs before a `wait` for {sorted(running)}')
            if step.get('background') is True:
                running.add(str(step.get('id', label)))
            if 'continue-on-error' in step:
                findings.append(f'{label} sets continue-on-error')
            if 'uses' in step:
                findings.extend(_continue_on_error_inside(step['uses'], label))
            bound = step.get('timeout-minutes')
            if bound is None:
                findings.append(f'{label} has no timeout-minutes')
            elif not isinstance(bound, int) or isinstance(bound, bool) or bound < 1:
                findings.append(f'{label}: timeout-minutes is {bound!r}, not a number of minutes')
            else:
                room += bound * (2 if 'uses' in step else 1)
        if running:
            findings.append(f'{where} has no `wait` for {sorted(running)}')
        room += RUNNER_PHASES_MINUTES
        job_bound = job.get('timeout-minutes')
        if not isinstance(job_bound, int) or isinstance(job_bound, bool) or job_bound < room:
            findings.append(f'{where}: timeout-minutes is {job_bound!r}, below the {room} its steps need')

    assert counted, 'no step of a job an alert reads was found'
    assert findings == [], findings


def test_the_producer_takes_every_field_but_the_computed_ones_and_hands_each_to_its_step() -> None:
    """The producer's inputs are the census's fields a caller passes, each handed to the step under its own name.

    A caller passes what only it knows -- the tier, the summary, the
    playbook, a key, details -- and the step fills in the rest from the run.
    An input the census does not carry is a field the issue never shows.
    The step reads each field from the variable named for it upper-cased
    (`kluster.scripts.alert`), so a field the step is handed under another
    name, or filled from another input, reaches the issue empty or as another
    field's value.
    """
    census = conventions.alert
    assert set(census.COMPUTED) <= set(census.FIELDS)
    inputs = mapping(_producer_call().get('inputs'), 'workflow_call inputs')
    assert set(inputs) == set(census.FIELDS) - set(census.COMPUTED)

    env = mapping(_producer_step(None).get('env'), 'the step env:')
    unbound: list[str] = []
    for field in sorted(inputs):
        filled = INPUT_IN_ENV.match(str(env.get(field.upper(), '')))
        if filled is None or filled.group(1) != field:
            unbound.append(f'{field}: env {field.upper()} from {env.get(field.upper())!r}')
    assert unbound == [], unbound


#: The variables GitHub sets on a step of a run raising an alert, as the
#: step reads them.
RUN_ENVIRONMENT = {
    'GITHUB_WORKFLOW_REF': 'Aetf/kluster/.github/workflows/drift.yml@refs/heads/main',
    'GITHUB_SERVER_URL': 'https://github.com',
    'GITHUB_REPOSITORY': 'Aetf/kluster',
    'GITHUB_RUN_ID': '42',
}


def test_the_alert_names_the_workflow_file_that_raised_it() -> None:
    """The source is the caller's workflow file, so it names a file anybody can find, whatever the `name:` says.

    And it is the default deduplication key: a key the caller passes is the
    key, and none is the source.
    """
    from kluster.scripts import alert

    passed = {'TIER': 'routine', 'SUMMARY': 'drift found', 'PLAYBOOK': 'docs/framework/ci.md §3.2'}

    keyed_by_source = alert.fields({**RUN_ENVIRONMENT, **passed})
    keyed = alert.fields({**RUN_ENVIRONMENT, **passed, 'KEY': 'drift-physical'})

    assert keyed_by_source['source'] == keyed_by_source['key'] == 'kluster/drift'
    assert (keyed['source'], keyed['key']) == ('kluster/drift', 'drift-physical')
    assert keyed['run'] == 'https://github.com/Aetf/kluster/actions/runs/42'


class RecordedForge:
    """The GitHub API as the alert's step calls it: recorded issues, listed as a query asks, and every write kept.

    A listing answers with the issues whose `state` and labels are the ones
    its query names, as GitHub's issue listing does, so a query that asked
    for closed issues as well would be answered with them.
    """

    def __init__(self, *issues: dict[str, object]) -> None:
        self.issues = list(issues)
        self.reads: list[str] = []
        self.writes: list[tuple[str, dict[str, object]]] = []

    def _listed(self, endpoint: str) -> list[dict[str, object]]:
        query = parse_qs(urlsplit(endpoint).query)
        (state,) = query.get('state', ['open'])
        labels = {label for value in query.get('labels', []) for label in value.split(',') if label}
        return [
            issue
            for issue in self.issues
            if state in ('all', issue['state'])
            and labels
            <= {str(cast('dict[str, object]', label)['name']) for label in cast('list[object]', issue['labels'])}
        ]

    def __call__(self, method: str, endpoint: str, body: bytes | None) -> str:
        if body is None:
            assert method == 'GET', (method, endpoint)
            self.reads.append(endpoint)
            # One page, as `gh api --paginate --slurp` hands it: an array of pages.
            return json.dumps([self._listed(endpoint)])
        assert method == 'POST', (method, endpoint)
        self.writes.append((endpoint, cast('dict[str, object]', json.loads(body))))
        return json.dumps({'number': 900})


#: The fields a caller of the producer passes, as its step reads them.
PASSED = {'TIER': 'routine', 'SUMMARY': 'drift found', 'PLAYBOOK': 'docs/framework/ci.md §3.2'}


def _issue(number: int, key: str, state: str = 'open') -> dict[str, object]:
    """An alert issue as the API lists it, written for `key` by an earlier alert."""
    from kluster.scripts import alert

    return {
        'number': number,
        'state': state,
        'body': f'An earlier alert.\n\n{alert.marker(key)}\n',
        'labels': [{'name': conventions.forge.ALERT.name}],
    }


def test_an_alert_whose_key_has_no_open_issue_opens_one() -> None:
    """The first alert of a key opens its issue in the ops repository, labeled, and carrying the key's marker.

    The marker is what the next alert of the key finds the issue by, so an
    issue opened without it is one every repeat opens again; the label is
    what the listing reads, likewise. Another key's issue and a pull request
    among the open ones are passed over.
    """
    from kluster.scripts import alert

    forge = RecordedForge(_issue(7, 'kluster/checks'), {**_issue(8, 'kluster/drift'), 'pull_request': {}})

    assert alert.main({**RUN_ENVIRONMENT, **PASSED, 'DETAILS': 'a commit subject'}, forge) == 0

    (listed,) = forge.reads
    assert listed.startswith(f'repos/{conventions.forge.OPS.full_name}/issues?')
    ((endpoint, issue),) = forge.writes
    assert endpoint == f'repos/{conventions.forge.OPS.full_name}/issues'
    assert issue['labels'] == [conventions.forge.ALERT.name]
    body = str(issue['body'])
    assert alert.marker('kluster/drift') in body.splitlines()
    for shown in ('drift found', 'docs/framework/ci.md §3.2', 'https://github.com/Aetf/kluster/actions/runs/42'):
        assert shown in body, shown
    assert 'a commit subject' in body
    assert 'drift found' in str(issue['title'])


def test_an_alert_whose_key_has_an_open_issue_comments_on_it() -> None:
    """A repeat is a comment on the key's open issue, the newest where a race opened two, and opens nothing."""
    from kluster.scripts import alert

    forge = RecordedForge(_issue(5, 'kluster/drift'), _issue(9, 'kluster/drift'), _issue(12, 'other'))

    assert alert.main({**RUN_ENVIRONMENT, **PASSED}, forge) == 0

    ((endpoint, comment),) = forge.writes
    assert endpoint == f'repos/{conventions.forge.OPS.full_name}/issues/9/comments'
    assert 'https://github.com/Aetf/kluster/actions/runs/42' in str(comment['body'])


def test_an_alert_whose_key_has_only_a_closed_issue_opens_a_fresh_one() -> None:
    """A closed issue is never commented on or reopened: the human closed it, and the next alert is news."""
    from kluster.scripts import alert

    forge = RecordedForge(_issue(5, 'kluster/drift', state='closed'))

    assert alert.main({**RUN_ENVIRONMENT, **PASSED}, forge) == 0

    ((endpoint, _),) = forge.writes
    assert endpoint == f'repos/{conventions.forge.OPS.full_name}/issues'


@pytest.mark.parametrize(
    'refused',
    [
        pytest.param({'TIER': 'urgent'}, id='urgent'),
        pytest.param({'TIER': 'heartbeat'}, id='heartbeat'),
        pytest.param({'KEY': 'ends --> early'}, id='comment-end'),
        *(
            pytest.param({'KEY': f'two{separator}lines'}, id=f'separator-{ord(separator):x}')
            for separator in '\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029'
        ),
    ],
)
def test_an_alert_the_producer_refuses_reads_and_writes_nothing(refused: dict[str, str]) -> None:
    """A tier other than the producer's, or a key whose marker line could not be found again, fails the step untouched.

    The step exits 1 with the refusal as an error annotation, so the alert
    job is red, and no call reaches the forge.
    """
    from kluster.scripts import alert

    forge = RecordedForge(_issue(5, 'kluster/drift'))

    assert alert.main({**RUN_ENVIRONMENT, **PASSED, **refused}, forge) == 1

    assert (forge.reads, forge.writes) == ([], [])


def test_a_run_whose_workflow_cannot_be_read_writes_nothing(tmp_path: Path) -> None:
    """A reference the step cannot read is refused by name before anything is read or written.

    The alert job runs on no pull request, so this case is what runs the
    producer's write step before a failure on `main` does: its own `run:` line
    under `bash`, from a tree holding only the paths its checkout fetches, with
    a `PATH` holding only a `python3`. So it holds the path the step names, the
    paths the checkout fetches, and that the step needs nothing past the
    standard library, `kluster.conventions` and `kluster.lib`. No `gh` is on the `PATH`, so a
    call reached would fail on that rather than on the reference.
    """
    checkout = tmp_path / 'checkout'
    fetched = str(mapping(_producer_step('actions/checkout@').get('with'), 'the checkout').get('sparse-checkout'))
    for path in fetched.split():
        shutil.copytree(ROOT / path, checkout / path, ignore=shutil.ignore_patterns('__pycache__'))
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'python3').symlink_to(sys.executable)
    bash = shutil.which('bash')
    assert bash is not None, 'no bash to run the step under'
    environment = {name: value for name, value in RUN_ENVIRONMENT.items() if name != 'GITHUB_WORKFLOW_REF'}

    done = process_sessions.run(
        [bash, '--noprofile', '--norc', '-eo', 'pipefail', '-c', str(_producer_step(None)['run'])],
        cwd=checkout,
        env={**environment, 'PATH': str(bin_dir), 'GITHUB_WORKFLOW_REF': 'kluster'},
        text=True,
        timeout=30,
    )

    assert done.returncode == 1, done.stderr
    assert "::error::GITHUB_WORKFLOW_REF 'kluster' is not of the form" in done.stdout, done.stdout + done.stderr


def test_every_tier_a_caller_passes_is_the_one_the_producer_writes() -> None:
    """A tier the producer refuses is a red alert job in place of its issue, at the caller's first failure on `main`.

    The producer writes one tier (`kluster.scripts.alert.TIER`), so a caller
    passing another of the census's tiers, or a spelling like `warning` that
    reads as a perfectly good tier to whoever wrote it, is green here and
    silent when it matters.
    """
    from kluster.scripts import alert

    callers = _producer_callers()

    assert 'drift.yml: alert' in callers
    passed = {name: mapping(job.get('with'), f'{name} with:').get('tier') for name, job in callers.items()}
    refused = sorted(f'{name} passes {tier!r}' for name, tier in passed.items() if tier != alert.TIER)
    assert refused == [], refused


def _alerts_as_written() -> dict[str, dict[str, str]]:
    """The alert each caller raises, as `<file>: <job>`, with every field the producer's step gives it.

    The step's own reading of its environment fills the fields
    (`kluster.scripts.alert.fields`), so an alert whose caller passes no `key`
    is keyed here as its issue is.
    """
    from kluster.scripts import alert

    written: dict[str, dict[str, str]] = {}
    for name, job in _producer_callers().items():
        file, _, _ = name.partition(':')
        workflow = f'{conventions.forge.DEPLOYMENT.full_name}/.github/workflows/{file}@refs/heads/main'
        passed = {field.upper(): str(value) for field, value in mapping(job.get('with'), f'{name} with:').items()}
        written[name] = alert.fields({**RUN_ENVIRONMENT, 'GITHUB_WORKFLOW_REF': workflow, **passed})
    return written


def test_every_alert_a_workflow_raises_has_an_entry_named_for_it() -> None:
    """The playbook rule as a gate, for the alerts the workflows raise: the one the cluster's rules are held to.

    An alert is named by its `key`, which its issue's title opens with, so
    whoever reads the issue finds under that name what to do. Each alert is
    handed to the cluster's gate (`apps_program.assert_playbooks_resolve`) in
    the shape of a rule, its key in the place of the rule's name.
    """
    alerts = _alerts_as_written()

    # A read that stopped finding callers would pass the gate on nothing.
    assert alerts['drift.yml: alert']['key'] == 'kluster/drift'
    apps_program.assert_playbooks_resolve(
        {
            'alert': alert['key'],
            'labels': {'tier': alert['tier']},
            'annotations': {'summary': alert['summary'], 'playbook': alert['playbook']},
        }
        for alert in alerts.values()
    )


def test_the_secret_the_producer_is_handed_is_the_one_the_map_fills() -> None:
    """Every caller hands the producer the alerts App's key, from where the register puts it.

    The name is a contract between the workflows and the `credentials` slot
    map, and a rename on either side is a mint that fails on an empty key at
    the first alert. Where the map puts it matters as much as what it calls
    it: a repository secret of this repository, because the alert job belongs
    to no stack and names no Environment, and an Environment secret is
    invisible to a job that does not.
    """
    from kluster.scripts.credentials import github_secrets, slots

    declared = set(mapping(_producer_call().get('secrets'), 'workflow_call secrets'))
    assert declared, 'the producer declares no secret'
    assert set(SECRET_IN_AN_EXPRESSION.findall(PRODUCER.read_text())) == declared

    callers = _producer_callers()
    assert 'drift.yml: alert' in callers
    handed: set[str] = set()
    for name, job in callers.items():
        secrets = mapping(job.get('secrets'), f'{name} secrets:')
        assert set(secrets) == declared, f'{name} hands {sorted(secrets)}, the producer declares {sorted(declared)}'
        handed |= {found for value in secrets.values() for found in SECRET_IN_AN_EXPRESSION.findall(str(value))}
    assert handed == {slots.ALERTS_APP_KEY}

    filled = [
        target
        for row in slots.ROWS.values()
        for target in row.targets
        if isinstance(target, github_secrets.Slot) and target.name == slots.ALERTS_APP_KEY
    ]
    assert filled == [github_secrets.Slot(repository=conventions.forge.DEPLOYMENT.full_name, name=slots.ALERTS_APP_KEY)]


def test_the_producer_mints_for_the_ops_repository_with_an_app_installed_there() -> None:
    """The client id the producer reads names an App the target repository carries.

    `actions/create-github-app-token` resolves the App's installation on the
    repositories it is asked for, so a client id whose App is not installed on
    the ops repository is a mint that fails at the first alert. The variable
    is this repository's (the workflow runs here), and the installation that
    matters is the ops repository's (the issue is written there): two rows of
    the forge, which `test_every_mint_here_names_an_app_installed_on_each_repository_it_mints_for`
    holds for every mint here. What this adds is the producer's own: the
    repository the mint asks for is the one the step writes to, which is the
    forge's (`kluster.scripts.alert`), and the permission the mint asks for.
    """
    mint = mapping(_producer_step('actions/create-github-app-token@').get('with'), 'the mint')

    variable = CLIENT_ID_VARIABLE.match(str(mint.get('client-id')))
    assert variable is not None, 'the client id is not read from a repository variable'
    values = {declared.name: declared.value for declared in conventions.forge.DEPLOYMENT.variables}
    assert variable.group(1) in values, (
        f'{variable.group(1)} is declared for {conventions.forge.DEPLOYMENT.name} nowhere'
    )
    client_ids = {app.client_id for app in conventions.forge.OPS.apps}
    assert values[variable.group(1)] in client_ids, (
        'the App the producer mints as is not installed on the ops repository'
    )

    assert mint.get('repositories') == conventions.forge.OPS.name

    # What opening an issue and commenting on one costs, and nothing else. An
    # absent permission input is not a narrower token but the widest one: the
    # mint then asks for every permission the installation has.
    permissions = {str(key): value for key, value in mint.items() if str(key).startswith(PERMISSION_INPUT)}
    assert permissions == {f'{PERMISSION_INPUT}issues': 'write'}, permissions


def test_the_alert_label_is_declared_and_on_no_public_repository() -> None:
    """The label the producer finds an alert's open issue by is declared, and only where the issues live.

    The producer lists open issues by this label to find the one an alert's
    `key` already has, and opens a new one carrying it (operations.md §4).
    The census entry is the only thing that makes the `github` stack declare
    it; a label the producer lists by and nothing declares is an empty list,
    and every repeat of an alert opens a second issue. It sits on the ops
    repository and on no public one, because alert issues never live in a
    public tracker (cluster/architecture.md §4.3).
    """
    carrying = [
        repository for repository in conventions.forge.REPOSITORIES if conventions.forge.ALERT in repository.labels
    ]

    assert carrying, 'no repository declares the alert label'
    assert [repository.name for repository in carrying if repository.public] == []


# --------------------------------------------------------------------------
# The local packages.
# --------------------------------------------------------------------------
# `Pulumi.yaml`'s `packages:` block is the recipe for every SDK under `sdks/`:
# for a bridged SDK, which release of Pulumi's any-Terraform-provider bridge,
# parameterized with which upstream provider at which version; for the CRD
# SDK, which kubernetes provider release, extended with which CRD manifest. No
# program reads the block -- it is `pulumi install`'s input -- and the SDK
# that command generates records what it was generated from in its own
# `pulumi-plugin.json`, which is what the engine resolves the plugin from at
# run time. Two artifacts of independent origin, so they can disagree: a
# version edited into the block is not a bump until the SDK is regenerated
# from it, and the cases below are what say so. They are the
# `uv sync --locked` of these packages.

PULUMI_YAML = ROOT / 'Pulumi.yaml'
PACKAGES = ROOT / 'packages'
SDKS = ROOT / 'sdks'

#: The generator every bridged entry of the block names, and the `name` every
#: bridged SDK's `pulumi-plugin.json` carries: the bridge is the plugin, and
#: the upstream provider is its parameter.
BRIDGE = 'terraform-provider'

#: The CRD SDK's entry, and the provider it extends: the provider is the
#: plugin, and the CRD manifest is the extension's parameter.
CRDS = 'crds'
KUBERNETES = 'kubernetes'


class Declared(NamedTuple):
    """One entry of the block: the bridge release and the provider it is parameterized with."""

    bridge: str
    provider: str
    version: str


def _block() -> dict[str, dict[str, Any]]:
    """Every entry of the block as written, keyed by the SDK it declares."""
    return yaml.safe_load(PULUMI_YAML.read_text())['packages']


def _declared_packages() -> dict[str, Declared]:
    """The bridged entries of the block, keyed by the SDK each declares."""
    return {
        name: Declared(str(entry['version']), str(entry['parameters'][0]), str(entry['parameters'][1]))
        for name, entry in _block().items()
        if entry['source'] == BRIDGE
    }


def _generated_plugin(directory: Path) -> dict[str, object] | None:
    """What an SDK under `directory` says it was generated from, as the engine reads it.

    `None` where there is no such file: a package with no `pulumi-plugin.json`
    is not a generated SDK at all, which is an answer rather than an error.
    """
    plugins = list(directory.glob('pulumi_*/pulumi-plugin.json'))
    if not plugins:
        return None
    (plugin,) = plugins
    return json.loads(plugin.read_text())


def _bridge_parameterization(provider: str, version: str) -> dict[str, dict[str, str]]:
    """How the bridge records its parameter inside the SDK it generates.

    `parameterization.value` is this JSON, base64-encoded. Transcribed from
    the bridge's own output rather than derived from anything here, which is
    what makes it the side the block cannot move. The coordinates are taken
    as the block spells them: the bridge would generate the same SDK from
    `Backblaze/b2`, but renovate's lookup against the OpenTofu registry is
    case-sensitive and finds only `backblaze/b2`, so the spelling the SDK
    records is the one the block has to hold.
    """
    return {'remote': {'url': f'registry.opentofu.org/{provider}', 'version': version}}


def test_every_sdk_is_declared_and_every_declaration_has_its_sdk() -> None:
    """The block and the directory list the same packages, both ways.

    An SDK the block does not declare is one `pulumi install` cannot regenerate
    and no bump can reach; a declaration with no SDK is an import that fails at
    the first `pulumi` run. Every entry counts, whichever generator it names:
    two do today, the bridge and the kubernetes provider, and each SDK they
    generate is held to its entry below.
    """
    declared = set(_block())
    committed = {path.name for path in SDKS.iterdir() if path.is_dir()}

    assert set(_declared_packages()), 'the block declares no bridged package'
    assert CRDS in declared, 'the block declares no CRD SDK'
    assert declared == committed, (
        f'declared but not committed: {sorted(declared - committed)}; committed but not declared: {sorted(committed - declared)}'
    )


@pytest.mark.parametrize('name', sorted(_declared_packages()))
def test_a_committed_sdk_was_generated_from_what_the_block_declares(name: str) -> None:
    """Each SDK's `pulumi-plugin.json` carries the bridge release and the provider the block names.

    The block is edited -- by renovate or by hand -- and the SDK is generated,
    so the two agree only when `pulumi install` has run since the edit. Every
    pin-bearing field is compared, and the parameter is compared decoded, so a
    provider swapped for another at the same version fails here too.
    """
    declared = _declared_packages()[name]
    plugin = _generated_plugin(SDKS / name)
    assert plugin is not None, f'sdks/{name} carries no pulumi-plugin.json'
    parameterization = cast('dict[str, str]', plugin['parameterization'])
    recorded = json.loads(base64.b64decode(parameterization['value']))

    stale = f'sdks/{name} was generated from a different declaration than Pulumi.yaml holds; run `pulumi install`'
    assert plugin['name'] == BRIDGE, stale
    assert plugin['version'] == declared.bridge, stale
    assert parameterization['name'] == name, stale
    assert parameterization['version'] == declared.version, stale
    assert recorded == _bridge_parameterization(declared.provider, declared.version), stale


def _pinned_provider(requirements: list[str], *, name: str, operator: str) -> str:
    """The version the one `<name><operator>` requirement in `requirements` names."""
    (version,) = [
        found.group(1)
        for requirement in requirements
        if (found := re.fullmatch(rf'{re.escape(name)}{re.escape(operator)}([\d.]+)', requirement))
    ]
    return version


def test_the_crd_sdk_is_held_to_the_pinned_kubernetes_provider() -> None:
    """`pyproject.toml`'s exact pin, the `crds` entry and the generated SDK name one provider release.

    The SDK registers every resource at the provider release it was generated
    against, so the release the program installs and the one the SDK carries
    are one fact written in four places (framework/pulumi.md §4): the pin, the
    entry's `version`, the SDK's `pulumi-plugin.json` and the floor the SDK's
    own `pyproject.toml` declares. The pin and the entry are edited -- by
    renovate, together, or by hand -- and the SDK is generated, so they agree
    only when `pulumi install` has run since the edit.
    """
    pinned = _pinned_provider(
        tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['dependencies'],
        name='pulumi-kubernetes',
        operator='==',
    )
    entry = _block()[CRDS]
    plugin = _generated_plugin(SDKS / CRDS)
    assert plugin is not None, f'sdks/{CRDS} carries no pulumi-plugin.json'
    parameterization = cast('dict[str, str]', plugin['extensionParameterization'])
    generated = tomllib.loads((SDKS / CRDS / 'pyproject.toml').read_text())['project']

    assert entry['source'] == KUBERNETES
    assert str(entry['version']) == pinned, (
        f'the {CRDS} entry of Pulumi.yaml names kubernetes {entry["version"]} and pyproject.toml pins {pinned}'
    )
    stale = f'sdks/{CRDS} was generated against another provider than Pulumi.yaml declares; run `pulumi install`'
    assert plugin['name'] == KUBERNETES, stale
    assert plugin['version'] == pinned, stale
    assert parameterization['name'] == CRDS, stale
    assert _pinned_provider(generated['dependencies'], name='pulumi_kubernetes', operator='>=') == pinned, stale


#: A path of the API document the extension embeds in its SDK: one collection
#: of a served version of a definition, or a single object or subresource of
#: it, as `/apis/<group>/<version>/[namespaces/{namespace}/]<plural>[/...]`.
API_PATH = re.compile(
    r'/apis/(?P<group>[^/]+)/(?P<version>[^/]+)/(?:namespaces/\{namespace\}/)?(?P<plural>[^/{]+)(?:/.*)?'
)


def _defined_resources(text: str) -> set[tuple[str, str, str]]:
    """Each served `(group, version, plural)` a CRD manifest defines.

    Read by libyaml's safe loader rather than PyYAML's pure-Python one, which
    takes seconds over a manifest of a megabyte.
    """
    return {
        (document['spec']['group'], version['name'], document['spec']['names']['plural'])
        for document in yaml.load_all(text, Loader=yaml.CSafeLoader)
        for version in document['spec']['versions']
        if version['served']
    }


def _sdk_resources(plugin: dict[str, object]) -> set[tuple[str, str, str]]:
    """Each `(group, version, plural)` the API document embedded in the CRD SDK has a path for.

    Every path has to parse: one that does not is a shape this reading does
    not know, and skipping it would let a resource go uncounted.
    """
    parameterization = cast('dict[str, str]', plugin['extensionParameterization'])
    document = json.loads(base64.b64decode(parameterization['value']))
    resources: set[tuple[str, str, str]] = set()
    for path in cast('dict[str, object]', document['paths']):
        found = API_PATH.fullmatch(path)
        assert found is not None, f'sdks/{CRDS} embeds an API path of a shape nothing here reads: {path}'
        resources.add((found['group'], found['version'], found['plural']))
    return resources


def test_the_crd_sdk_was_generated_from_the_committed_manifest() -> None:
    """The resources the SDK carries are the ones the manifest its entry names defines, both ways.

    The SDK embeds the API document the provider built from the manifest, not
    the manifest's bytes, and every schema in that document is normalized into
    shared definitions, so a field edited inside one has no offline seam. What
    the document does keep is one path per served version of each definition,
    and that set read off the SDK has to be the set read off the manifest: a
    definition or a served version added to or removed from it without
    a regeneration fails here, by name. That the manifest is the script's own
    output is `test_update_crds`'.
    """
    (manifest,) = [
        value for name, _, value in (it.partition('=') for it in _block()[CRDS]['extensions']) if name == 'crd-manifest'
    ]
    defined = _defined_resources((ROOT / manifest).read_text())
    plugin = _generated_plugin(SDKS / CRDS)
    assert plugin is not None, f'sdks/{CRDS} carries no pulumi-plugin.json'
    generated = _sdk_resources(plugin)

    assert defined, 'the manifest defines nothing'
    stale = f'; sdks/{CRDS} was generated from another manifest than {manifest}, run `pulumi install`'
    assert sorted(defined - generated) == [], f'in the manifest and not the SDK{stale}'
    assert sorted(generated - defined) == [], f'in the SDK and not the manifest{stale}'


#: The bridge's repository on GitHub, whose releases renovate reads its version
#: from.
BRIDGE_REPOSITORY = 'pulumi/pulumi-terraform-provider'


def test_renovate_reads_every_entry_of_the_packages_block() -> None:
    """The custom managers reach every pin the block holds, and the pins they read are the block's.

    The bridge release, which every entry pins and one bump moves everywhere,
    and the provider each entry is parameterized with. Renovate reads its
    configuration from the default branch, so a pattern that stopped matching
    an entry -- a key renamed, a line inserted between the two it spans --
    would open no pull request and report nothing. Reading the block as
    written with the managers here is what makes that a red check on the
    change that did it.
    """
    declared = _declared_packages()
    pins = pins_off(renovate_config(), 'Pulumi.yaml')

    bridges = [pin.value for pin in pins if pin.name == BRIDGE_REPOSITORY]
    providers = [(pin.name, pin.value) for pin in pins if pin.datasource == BRIDGE]

    assert bridges == [entry.bridge for entry in declared.values()]
    assert providers == [(entry.provider, entry.version) for entry in declared.values()]


def test_renovate_reads_the_crd_entrys_provider_as_the_pinned_dependency() -> None:
    """A custom manager reads the release `pyproject.toml` pins off the `crds` entry, as that same dependency.

    The same name through the same data source is what lets renovate see one
    dependency in two files, propose one release for both, and the `kubernetes
    provider` rule put both edits on one branch; a pattern that stopped
    matching the entry would leave the pin to move alone, which the held-equal
    case above then turns red on every provider bump.
    """
    read = [
        (pin.datasource, pin.package, pin.value)
        for pin in pins_off(renovate_config(), 'Pulumi.yaml')
        if pin.name == 'pulumi-kubernetes'
    ]

    assert read == [('pypi', 'pulumi-kubernetes', str(_block()[CRDS]['version']))]


def test_the_unattended_route_for_a_bump_sets_aside_the_block_and_nothing_else() -> None:
    """`classify` admits a bump of the block, and the key it sets aside is the block `sdks/` is generated from.

    A bump of `packages:` is the one change to a `Pulumi.*` path that merges
    unattended: the block is the generator's recipe, no stack program reads it,
    and `checks` holds every `sdks/<name>` to it. The admission compares the
    two revisions with that block removed, and the key it removes has to be
    *this* block -- remove `config:` instead and a stack configuration change
    merges on a proof that never looked at it, while the bump it was for stops
    merging, which reads as caution rather than as the fault it is.

    Held on this repository's own `Pulumi.yaml`: an edit to each of its
    top-level keys in turn is set aside exactly when that key holds the block
    the SDK cases read.
    """
    recipe = cast('dict[str, object]', yaml.safe_load(PULUMI_YAML.read_text()))

    set_aside = {
        key for key in recipe if noop_automerge.unchanged_but_for_the_block(recipe, {**recipe, key: 'an edit'})
    }

    assert set_aside == {key for key, value in recipe.items() if value == _block()}


def test_nothing_under_packages_is_a_generated_sdk() -> None:
    """`packages/` is what this repository authors; a generated SDK belongs under `sdks/`.

    Held by what a generated SDK is -- one carrying the `pulumi-plugin.json`
    its generator writes -- rather than by listing the directories, so an SDK
    added on the wrong side of the line fails by name, whichever generator
    wrote it. A directory with no plugin file is something this repository
    authors, which is what `packages/` is for: today the CRD manifest one of
    the SDKs is generated from.
    """
    generated = [path.name for path in PACKAGES.iterdir() if path.is_dir() and _generated_plugin(path) is not None]

    assert generated == [], f'generated and committed under packages/ rather than sdks/: {generated}'


# --------------------------------------------------------------------------
# The stack census.
# --------------------------------------------------------------------------


def test_the_state_backend_stack_keeps_its_state_committed() -> None:
    # rfc-006 §4 declares the appliance in it, the backend every other stack
    # keeps its state in, which must exist before Pulumi can act
    # (framework/ci.md §1), so that backend cannot hold its own.
    assert conventions.OPERATOR_STACKS[conventions.STACK_NAMES.state_backend] is conventions.StateHome.COMMITTED


def test_every_operator_stack_is_a_stack_of_the_census() -> None:
    # A name outside the census is a stack the driver runs, and a passphrase
    # the `credentials` command generates and escrows, for a stack nothing
    # declares.
    assert set(conventions.OPERATOR_STACKS) <= set(conventions.STACK_NAMES)


# --------------------------------------------------------------------------
# The stack outputs.
# --------------------------------------------------------------------------
# `conventions.PHYSICAL_OUTPUTS` is the one spelling of the `physical` stack's
# export names; the exporter and every reader take theirs from it. That the
# program exports the enumeration's names and nothing else, and that what one
# program reads the other exports, are held where the programs run
# (`test_physical_stack`). What is left here is the identity table's relation
# to the roster.


def test_every_continuous_integration_member_has_an_identity_export_and_nothing_else_does() -> None:
    """The identity table is keyed by the roster, both ways.

    A roster member with no export would join no job, having no secret to be
    pushed; an export naming a member the roster does not carry would index an
    identity the overlay never generated, and fail the run there.
    """
    assert set(conventions.PHYSICAL_OUTPUTS.ci_identity) == set(conventions.overlay.CI_MEMBERS)


# --------------------------------------------------------------------------
# The backup retention classes.
# --------------------------------------------------------------------------
# `conventions.backup.max_age` is the one rule for when a scheduled backup is
# stale, and a retention class's `max_age` is that rule's answer for its
# `period`, spelled in the alert rules' duration syntax. The rule and the
# spelling are computations, so the values they have to keep producing are held
# as literals. The classes are a census of the module, found and not listed, so
# the period of a class is held to the cron line beside it from the day it is
# declared, and the rule cannot be fed a cadence the scheduler does not run.

#: Every retention class the module declares, found rather than listed.
RETENTION = [value for value in vars(backup).values() if isinstance(value, conventions.RetentionClass)]

#: What a cron line looks like for each cadence a class may state: one time
#: of day on every day, or one time of day on one day of the week. A class
#: with a cadence this table lacks fails below by name, and the row it needs
#: is written here, not guessed.
CRON_SHAPES = {
    dt.timedelta(days=1): re.compile(r'^\d+ \d+ \* \* \*$'),
    dt.timedelta(weeks=1): re.compile(r'^\d+ \d+ \* \* [0-6]$'),
}


def test_stale_is_one_and_a_half_periods() -> None:
    # A run that is merely late is inside it; a run that was missed is half a
    # period overdue by the time it runs out.
    assert conventions.max_age(dt.timedelta(days=1)) == dt.timedelta(hours=36)
    assert conventions.max_age(dt.timedelta(hours=1)) == dt.timedelta(minutes=90)
    assert conventions.max_age(dt.timedelta(weeks=1)) == dt.timedelta(hours=252)


@pytest.mark.parametrize(
    ('delta', 'text'),
    [
        (dt.timedelta(hours=36), '36h'),
        (dt.timedelta(hours=252), '252h'),
        (dt.timedelta(weeks=1), '1w'),
        (dt.timedelta(minutes=90), '90m'),
    ],
)
def test_a_duration_is_spelled_in_the_largest_unit_that_divides_it(delta: dt.timedelta, text: str) -> None:
    # The syntax has no fractions, so ten and a half days is hours, not days.
    assert conventions.duration(delta) == text


def test_a_duration_below_a_second_has_no_spelling() -> None:
    with pytest.raises(ValueError, match='whole number of seconds'):
        _ = conventions.duration(dt.timedelta(milliseconds=500))


def test_the_census_found_the_classes() -> None:
    assert RETENTION, 'no RetentionClass at module scope: the census walked nothing'
    assert set(RETENTION) == set(conventions.RETENTION_CLASSES)


@pytest.mark.parametrize('retention', RETENTION, ids=lambda r: r.name)
def test_every_class_s_period_is_what_its_cron_line_says(retention: conventions.RetentionClass) -> None:
    # Two spellings of one cadence: the cron line the scheduler reads and the
    # period the threshold is derived from. Held the way the appliance's
    # timer is held to its period (`test_dump_schedule.py`), so a period
    # cannot be chosen to make the rule produce a threshold someone had in
    # mind.
    shape = CRON_SHAPES.get(retention.period)
    assert shape is not None, f'{retention.name} runs every {retention.period}, a cadence CRON_SHAPES has no row for'
    assert shape.match(retention.schedule), f'{retention.name}: {retention.schedule!r} is not a {retention.period} line'


# --------------------------------------------------------------------------
# The glossary.
# --------------------------------------------------------------------------
# `conventions`' module docstring keeps the vocabulary (style/README.md under
# "Naming"): a term per concept, and under `Not:` the words a diff does not
# introduce for it. It is prose, so nothing stops it naming a term the tree
# never uses or refusing a word the package itself goes on using. The one side
# it is not the source of is the package's own text -- its identifiers, its
# docstrings and its comments -- which is what it is held against here.

CONVENTIONS = Path(conventions.__file__).parent

#: Where the glossary starts in the module docstring: the heading and its
#: underline, on lines of their own.
GLOSSARY_HEADING = 'Glossary\n--------\n'
#: An underlined heading, which is how the docstring opens a section.
SECTION_HEADING = re.compile(r'^\S.*\n-{3,}$', re.MULTILINE)
#: A code span in prose quotes a value or an identifier -- the wire label
#: `zt`, a retired `GW_*` -- and is not the prose using the word.
CODE_SPAN = re.compile(r'`[^`\n]*`')
#: A word of prose. A hyphenated compound is one word, so `lan-gw` in a
#: comment is not the prose using `gw`.
PROSE_WORD = re.compile(r'[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*')
#: The pieces of one `_`-separated part of an identifier: `ZtMember` is `Zt`
#: and `Member`, `ADGUARD_API_PORT` is three, `IPv4Address` splits into
#: fragments that match no word anyone would list.
CAMEL_PIECE = re.compile(r'[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z0-9]+|[A-Z]+')


class GlossaryEntry(NamedTuple):
    """One entry: the term, and the words the entry refuses for it."""

    term: str
    refused: tuple[str, ...]


class Words(NamedTuple):
    """One run of words the package uses: an identifier's pieces, or a docstring's or comment's prose."""

    file: str
    words: tuple[str, ...]


def _glossary(doc: str) -> list[GlossaryEntry]:
    """The entries of the glossary section, in order.

    A headword is an unindented line whose next line is indented; the indented
    lines below it are the entry. The preamble is unindented too, and is
    passed over because no indented line follows any line of it.

    The glossary has to be the docstring's last section, because the scan
    below leaves out everything from its heading on: a section after it would
    be prose nobody reads for refused words.
    """
    _, found, section = doc.partition(GLOSSARY_HEADING)
    assert found, 'the conventions docstring carries no glossary section'
    assert not SECTION_HEADING.search(section), 'the glossary is not the last section of the docstring'
    lines = section.splitlines()
    entries: list[GlossaryEntry] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if not line or line[0].isspace() or index == len(lines) or not lines[index].startswith('    '):
            continue
        body: list[str] = []
        while index < len(lines) and lines[index].startswith('    '):
            body.append(lines[index].strip())
            index += 1
        entries.append(GlossaryEntry(line.strip(), _refused(line.strip(), body)))
    return entries


def _refused(term: str, body: list[str]) -> tuple[str, ...]:
    """The words an entry's `Not:` lists: from the colon to the line ending in a period.

    Read to the period rather than to the end of the line, because the entries
    wrap at the docstring's width and a list read one line deep would drop
    whatever the wrap carried over -- half a phrase, silently, or a trailing
    comma's empty word, which as a phrase of no words is in every run.
    """
    for start, text in enumerate(body):
        if not text.startswith('Not:'):
            continue
        end = next((at for at in range(start, len(body)) if body[at].endswith('.')), len(body) - 1)
        listed = ' '.join(body[start : end + 1]).removeprefix('Not:').rstrip('.')
        refused = tuple(word.strip() for word in listed.split(','))
        assert all(refused), f'{term}: the Not: line lists an empty word: {listed!r}'
        return refused
    return ()


def _phrase(text: str) -> tuple[str, ...]:
    """A term or a refused phrase as the words it has to appear as."""
    return tuple(word.lower() for word in PROSE_WORD.findall(text))


def _identifier_words(name: str) -> tuple[str, ...]:
    return tuple(piece.lower() for part in name.split('_') for piece in CAMEL_PIECE.findall(part))


def _prose_words(text: str) -> tuple[str, ...]:
    """The words of a docstring or a comment, its code spans left out.

    The glossary section itself is left out too: it is the one place that names
    the words it refuses.
    """
    text = text.partition(GLOSSARY_HEADING)[0]
    return tuple(word.lower() for word in PROSE_WORD.findall(CODE_SPAN.sub(' ', text)))


def _vocabulary(package: Path) -> list[Words]:
    """Every run of words a module of the package uses, tagged with its file.

    Identifiers come from the syntax tree: names, attributes, definitions,
    parameters, keywords and imports. Prose is every string that stands as a
    statement of its own -- a module, class, function or attribute docstring --
    and every block of comments; a string that is a value is a value, not the
    package speaking. The runs are kept apart so that a phrase has to occur
    within one identifier or one piece of prose to count -- and a block of
    comment lines is one piece, because that is how a `#:` attribute doc
    wraps, and a phrase broken across two of its lines is still the package
    using it.
    """
    runs: list[Words] = []
    for path in sorted(package.glob('*.py')):
        file = path.name
        source = path.read_text()
        for node in ast.walk(ast.parse(source)):
            names: list[str] = []
            match node:
                case ast.Name(id=name) | ast.Attribute(attr=name) | ast.arg(arg=name):
                    names.append(name)
                case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                    names.append(name)
                case ast.keyword(arg=str(name)) | ast.alias(name=name):
                    names.append(name)
                case ast.ImportFrom(module=str(module)):
                    names.extend(module.split('.'))
                case ast.Expr(value=ast.Constant(value=str(prose))):
                    runs.append(Words(file, _prose_words(prose)))
                case _:
                    pass
            runs.extend(Words(file, _identifier_words(name)) for name in names)
        runs.extend(Words(file, _prose_words(block)) for block in _comment_blocks(source))
    return runs


def _comment_blocks(source: str) -> Iterator[str]:
    """Each run of comment lines, joined: consecutive lines starting at one column are one block."""
    block: list[str] = []
    last: tuple[int, int] | None = None
    for token in tokenize.generate_tokens(iter(source.splitlines(keepends=True)).__next__):
        if token.type != tokenize.COMMENT:
            continue
        row, column = token.start
        if block and last != (row - 1, column):
            yield ' '.join(block)
            block = []
        block.append(token.string.lstrip('#'))
        last = (row, column)
    if block:
        yield ' '.join(block)


def _uses(run: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    """Whether the phrase occurs in the run as consecutive whole words."""
    return any(run[start : start + len(phrase)] == phrase for start in range(len(run) - len(phrase) + 1))


def _files_using(phrase: tuple[str, ...], vocabulary: Iterable[Words]) -> list[str]:
    return sorted({run.file for run in vocabulary if _uses(run.words, phrase)})


def test_the_glossary_names_terms_the_package_uses_and_refuses_words_it_does_not(tmp_path: Path) -> None:
    """Each term is a word the package uses; each refused word is one it does not.

    The first half keeps a term nobody uses out of the glossary; the second
    keeps the package that defines the vocabulary from using the words it
    refuses. Neither is a mirror: the glossary is prose the reviewer reads,
    and the package's identifiers, docstrings and comments are text the
    glossary does not generate.

    The scan is exercised on a module written here first, one refused word in
    each channel it reads and one phrase wrapped across two comment lines, so
    a channel it stopped reading fails this case rather than leaving the
    second half silent.
    """
    control = tmp_path / 'control.py'
    control.write_text(
        '"""A docstring saying refusedone, and `refusedfour` in a code span."""\n'
        '# a comment saying refusedtwo, and hyphen-refusedfive, then wrapped\n'
        '# refusedseven on the next line of the same block\n'
        'REFUSED_THREE = "refusedsix"\n'
    )
    reached = _vocabulary(tmp_path)
    assert _files_using(('refusedone',), reached) == ['control.py']
    assert _files_using(('refusedtwo',), reached) == ['control.py']
    assert _files_using(('refused', 'three'), reached) == ['control.py']
    assert _files_using(('wrapped', 'refusedseven'), reached) == ['control.py']
    for quoted in ('refusedfour', 'refusedfive', 'refusedsix'):
        assert _files_using((quoted,), reached) == [], quoted

    entries = _glossary(cast(str, conventions.__doc__))
    assert entries, 'the glossary section carries no entry'
    vocabulary = _vocabulary(CONVENTIONS)

    unused = [entry.term for entry in entries if not _files_using(_phrase(entry.term), vocabulary)]
    assert not unused, f'the glossary names a term the conventions package never uses: {unused}'

    used = {
        word: files for entry in entries for word in entry.refused if (files := _files_using(_phrase(word), vocabulary))
    }
    assert not used, f'the conventions package uses a word its own glossary refuses: {used}'


# -- the served zones, and the route label (rfc-007 §5.2) ---------------------


def test_the_route_label_is_one_label_this_program_owns() -> None:
    ((key, value),) = conventions.routes.ROUTE_LABEL.items()

    assert key.startswith(f'{conventions.LABEL_DOMAIN}/')
    assert value


# -- the sealed values (rfc-007 §6.2) ------------------------------------------


def test_every_sealed_value_is_declared_by_a_stack_of_the_census() -> None:
    assert {value.stack for value in conventions.sealed.VALUES.values()} <= set(conventions.STACK_NAMES)


def test_every_value_credentials_seals_but_a_repository_secrets_writer_key_is_sealed_strict() -> None:
    # Name and namespace bound into the ciphertext: nothing about one of these
    # will be renamed. A backed namespace's writer key is the exception, opened
    # under every repository Secret's name in its namespace (`test_sealing`),
    # and the archive bucket's is another, opened under its claim's;
    # the etcd snapshots' writer key, which one Secret reads, is not.
    writer = {*conventions.sealed.NAMESPACE_WRITER_KEYS, conventions.sealed.ARCHIVE_WRITER_KEY}
    others = {value.scope for value in conventions.sealed.VALUES.values() if value not in writer}

    assert others == {conventions.sealed.SealingScope.STRICT}


def test_every_backed_namespace_has_a_writer_key_row_for_each_family() -> None:
    """`physical` mints one key per family of each backed namespace, and `credentials` seals each by its row.

    A namespace or a family the rows missed would be a key minted and never
    sealed, and every repository Secret of that namespace would wait for it.
    Each row carries the fields a repository Secret takes the key's halves
    under, which `claim` refuses anything else of.
    """
    census = conventions.BACKED_NAMESPACES
    assert census, 'nothing to check: the census names no namespace'

    for namespace, families in census.items():
        assert families, f'{namespace} backs up nothing, so it does not belong in the census'
        for family in families:
            row = conventions.sealed.writer_key(namespace, family)
            assert conventions.sealed.VALUES.get(row.name) == row, (namespace, family)
            assert row.namespace == namespace
            assert frozenset(row.keys) == conventions.WRITER_KEY_FIELDS
    assert len(conventions.sealed.NAMESPACE_WRITER_KEYS) == sum(len(families) for families in census.values())
    assert len({row.name for row in conventions.sealed.NAMESPACE_WRITER_KEYS}) == len(
        conventions.sealed.NAMESPACE_WRITER_KEYS
    )
    # A stack named for a namespace nothing backs up seals nothing.
    assert set(conventions.sealed.WRITER_KEY_STACKS) <= set(census)


def test_every_sealed_value_of_a_namespace_is_declared_by_one_stack() -> None:
    """A namespace's Secrets are declared by one stack, so a writer key is sealed where the rest of its namespace is.

    The stack that declares a namespace's consumers is the one whose
    configuration they read their ciphertexts from. A writer key sealed for
    another stack -- `apps`, for a namespace `k8s-base` declares -- is
    ciphertext in a configuration nothing in that namespace reads, and the
    backup that needs it never gets a key.
    """
    stacks: dict[str, set[str]] = {}
    for value in conventions.sealed.VALUES.values():
        stacks.setdefault(value.namespace, set()).add(value.stack)

    assert {namespace: held for namespace, held in stacks.items() if len(held) > 1} == {}


def test_no_two_sealed_values_share_a_path() -> None:
    paths = [(value.stack, value.path(key)) for value in conventions.sealed.VALUES.values() for key in value.keys]

    assert len(paths) == len(set(paths))
    assert all(value.keys for value in conventions.sealed.VALUES.values())


def test_the_dkim_key_every_mail_zone_publishes_is_the_one_conventions_holds() -> None:
    """One public key, two readers: the `dns` stack publishes it, and `dkim-exim record` holds a private key to it.

    The constant lives here rather than in the `dns` component because a
    script may not import a component, so this is what keeps the record the
    zones carry and the key the command checks from being two values.
    """
    anchors = dns_base.AnchorAddresses(
        cluster_v4='203.0.113.10',
        cluster_v6='2001:db8::10',
    )
    for zone in dns_base.MAIL_ZONES:
        published = [
            record.content
            for record in zone_records(zone, dns_base.blocks(anchors=anchors))
            if record.label == 'k8s._domainkey'
        ]
        # Every TXT string is quoted, and a value over 255 characters is stored
        # and read back as several character-strings, which join to the value.
        joined = [''.join(re.findall(r'"([^"]*)"', str(content))) for content in published]
        assert joined == [conventions.DKIM_K8S], zone
    tags = {
        name.strip(): value.strip()
        for name, _, value in (tag.partition('=') for tag in conventions.DKIM_K8S.split(';'))
    }
    assert tags['v'] == 'DKIM1'
    assert isinstance(serialization.load_der_public_key(base64.b64decode(tags['p'])), rsa.RSAPublicKey)


@pytest.mark.parametrize('value', conventions.sealed.VALUES.values(), ids=conventions.sealed.VALUES)
def test_the_command_a_sealed_value_names_is_the_one_the_register_seals_it_with(
    value: conventions.sealed.SealedValue,
) -> None:
    """A refusal of an absent value sends the operator to `sealed_by`, so it must be the command that writes the value.

    The other side of the seam is the `credentials` program's own spelling of
    the same decision: the register row whose SealedSecret targets hold the
    value, which `tests/test_slots.py` proves is exactly one, and the command
    tree its parser carries. The row named must be that register row, and
    the row and the verb together a command the parser reaches.
    """
    sealing = [
        name
        for name, row in slots.ROWS.items()
        if any(isinstance(target, slots.SealedSecret) and target.what == value for target in row.targets)
    ]
    commands = {path for path, _ in tree(cli.build_parser())}

    assert sealing == [value.sealed_by.row]
    assert ('derived', value.sealed_by.row, value.sealed_by.verb) in commands


def test_a_sealed_values_path_refuses_a_key_it_does_not_carry() -> None:
    with pytest.raises(KeyError):
        _ = conventions.sealed.DNS01_TOKEN.path('token')


def test_a_connector_whose_redirects_the_census_spells_out_has_no_sealed_one() -> None:
    """Its key would be one the value does not carry, so a reader is stopped here rather than at a path that holds nothing."""
    key = conventions.sealed.connector_redirect_key(_connector(redirects=conventions.sso.Redirects.SEALED))

    assert key == 'claude-redirect'
    with pytest.raises(ValueError):
        _ = conventions.sealed.connector_redirect_key(_connector())


def test_the_scope_a_secret_is_declared_at_is_the_one_values_are_sealed_at() -> None:
    assert lib_k8s.SealingScope is conventions.sealed.SealingScope


def test_every_declared_hosts_overlay_entry_is_on_the_roster() -> None:
    """A host's names answer at its entry's address, which reaches the machine only where the overlay places it."""
    members = [host for host in conventions.hosts.HOSTS if host.overlay is not None]
    assert members
    for host in members:
        assert host.overlay in conventions.overlay.ROSTER, host.label


def test_two_hosts_under_one_label_are_refused() -> None:
    first, second, *_ = invented_hosts.HOSTS

    with pytest.raises(ValueError):
        _ = conventions.hosts.validated((first, dataclasses.replace(second, label=first.label)))


@pytest.mark.parametrize('host', invented_hosts.HOSTS, ids=lambda host: host.label)
def test_a_host_of_any_shape_is_refused_a_label_of_two_dns_labels(host: conventions.hosts.HostEntry) -> None:
    with pytest.raises(ValueError):
        _ = dataclasses.replace(host, label='two.labels')


def test_a_host_is_refused_an_ssh_port_no_socket_listens_on() -> None:
    first, *_ = invented_hosts.SSH_HOSTS

    with pytest.raises(ValueError):
        _ = dataclasses.replace(first, internet_ssh=0)


#: The overlay entry of the hosts the cases below build, at an address an interface at home can have as well.
HOST_MEMBER = conventions.overlay.EnrolledMember(
    name='Member',
    node_id='0000000009',
    address=conventions.SERVER_LAN.v4[212],
    role=conventions.overlay.Role.PERSONAL,
)


@pytest.mark.parametrize(
    'addresses',
    [
        pytest.param((), id='none'),
        pytest.param((ipaddress.IPv4Address('192.0.2.1'), ipaddress.IPv4Address('192.0.2.1')), id='one twice'),
    ],
)
def test_a_fixed_host_with_no_address_or_one_twice_is_refused(addresses: tuple[ipaddress.IPv4Address, ...]) -> None:
    with pytest.raises(ValueError):
        _ = conventions.hosts.FixedHost('fixed', addresses=addresses, overlay=HOST_MEMBER)


def _interface(host: int, mac: str) -> conventions.SiteDevice:
    return conventions.SiteDevice(network=conventions.SERVER_LAN, v4=conventions.SERVER_LAN.v4[host], mac=mac)


@pytest.mark.parametrize(
    'home',
    [
        pytest.param((), id='none'),
        pytest.param((_interface(210, '02:00:5e:00:00:d1'), _interface(210, '02:00:5e:00:00:d2')), id='one address'),
        pytest.param((_interface(210, '02:00:5e:00:00:d1'), _interface(211, '02:00:5E:00:00:D1')), id='one MAC'),
        pytest.param((_interface(212, '02:00:5e:00:00:d1'),), id='the overlay address'),
    ],
)
def test_a_roaming_host_with_no_interface_or_a_repeated_address_or_mac_is_refused(
    home: tuple[conventions.SiteDevice, ...],
) -> None:
    """Its LAN answer is each interface's address and then its overlay address, so none of them repeats another."""
    with pytest.raises(ValueError):
        _ = conventions.hosts.RoamingHost('roaming', home=home, overlay=HOST_MEMBER)
