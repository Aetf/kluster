"""The homelab worker: one VM under libvirt on the home site's own host."""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address

from kluster.conventions.site import SERVER_LAN, SiteHost, eui64_link_local

#: The homelab host on the server LAN, at the address the homelab member's
#: mapping lands on: the gateway's UPnP service maps a port to whatever
#: address asks for it, so the controller's fixed-IP reservation for the MAC
#: holds the IPv4 address, and no lease moves the mapping's endpoint. The
#: proxy's legacy vhosts are dialed at that address too, so the reservation
#: outlasts the mapping while their census has a row. The reservation is a row
#: of the gateway's census (physical/gateway.md §4.2 rule 8). The host forms its ULA on the server LAN by EUI-64 of the same
#: MAC, which is what the type requires.
HOMELAB_HOST = SiteHost(network=SERVER_LAN, v4=IPv4Address('192.168.80.238'), mac='50:eb:f6:b5:79:fd')

#: The homelab host as the device plane names it: a DHCP-derived name the
#: gateway's own resolver answers and no public one does (dns.md §4 item 1).
#: It is for what follows the host by name. A declaration that dials the host
#: names `HOMELAB_HOST`'s address instead, which needs no resolver.
HOMELAB_HOST_NAME = 'aetf-arch-homelab.home.arpa'

#: A pure worker, because the control plane is cloud-side (nodes.md §4.2).
HOMELAB_NODE = 'worker'

#: Its address is a constant rather than a lease: the gateway's FRR names it
#: as a BGP neighbor, the peer-port forward sends traffic to it and day 1's
#: apid calls name the node by it, so it is configured statically in machine
#: config on one side and read from here on the others
#: (physical/homelab-host.md §2).
#: Nodes number from `.10`; `.1` is the gateway's leg and `HOMELAB_HOST_LEG_IPV4`
#: the homelab host's own.
HOMELAB_NODE_IPV4 = IPv4Address('192.168.70.10')

#: The MAC the worker's one interface is declared with. A convention rather
#: than the provider's choice because an address is derived from it: the kernel
#: forms the worker's link-local on the uplink from this MAC, and the gateway
#: routes the `lan` pool's IPv6 VIPs through that link-local. A generated MAC
#: changes with every replacement of the domain, and the gateway's routes would
#: then point at an address nothing holds, with nothing reporting it. In QEMU's
#: locally administered range, and distinct from every other guest's on the
#: host (physical/homelab-host.md §2).
#:
#: **Changing it once the domain exists is a migration.** The gateway's next
#: hop is derived from it and moves on the next `up`, while the running domain
#: keeps the MAC it was created with: the provider applies this value when it
#: creates the domain and never in place. So the change lands only when the
#: domain is replaced, in the same `up` or a later one; until then the IPv6
#: VIPs go nowhere, and the only sign is a domain diff that never converges.
HOMELAB_NODE_MAC = '52:54:00:07:00:0a'

#: The worker's link-local address on the cluster VLAN, derived from its MAC
#: rather than typed beside it, so the two cannot disagree: the next hop the
#: gateway's routing configuration sets for every IPv6 route the worker
#: announces (`components.gateway.routing`).
HOMELAB_NODE_LINK_LOCAL = eui64_link_local(HOMELAB_NODE_MAC)

#: The homelab host's own leg on the bridge, on the cluster VLAN: host
#: preparation rather than anything this program declares, and the address the
#: worker reaches the NAS at (physical/homelab-host.md §2, §5).
HOMELAB_HOST_LEG_IPV4 = IPv4Address('192.168.70.2')

#: The port the host's node exporter listens on, at the host's leg alone: host
#: preparation, as the leg is, which vmagent's scrape of the host names
#: (physical/homelab-host.md §4, §7).
HOMELAB_HOST_EXPORTER_PORT = 9109

#: The ZFS pools the host has imported while it is whole: `fast` holds the
#: worker's pool disk (`HOMELAB_POOL_DISK_DIR`), and `nas` the export
#: (`NAS_EXPORT`). Host facts, which the alert on an unavailable pool is
#: declared from, one for each (physical/homelab-host.md §7).
HOMELAB_HOST_POOLS = ('fast', 'nas')

#: The one NFS export the host serves the worker, whole: a single filesystem
#: with no dataset boundary under it, so a NAS claim names its path under this
#: root and no export changes for a new path (physical/homelab-host.md §5). It
#: squashes every client to its anonymous user, which is who a pod writes as.
NAS_EXPORT = '/mnt/nas'

#: The worker's size, its end state on the host's 128 GiB (125 GiB usable):
#: twice what the migration's workload set comes to with every peak at once,
#: which leaves room for applications not yet sized, and about 90 GiB of the
#: host for what runs beside the cluster (nodes.md §4.2). No wave of the migration changes it
#: (migration.md §0 rule 4).
#: Changing *these two* is an edit here and a previewed apply: `vcpu` and
#: `memory` replace the domain, which is a stop, an undefine, a define and a
#: start with the disk — a separate resource — surviving, so the cost is a
#: drained window rather than a rebuild.
HOMELAB_VCPUS = 16
HOMELAB_MEMORY_GIB = 32

#: The worker's system disk's capacity, in GiB: the size the disk has when the
#: program creates it, and the size the growth of a running disk keeps it at.
#: It is sized for what EPHEMERAL holds, the images, the logs, the agents'
#: buffers and the pods' `emptyDir`s, by cluster/nodes.md §4.2's rule, which
#: holds the figures; the claims are on the pool disk
#: (`HOMELAB_POOL_DISK_GIB`). The file is sparse,
#: so this is a ceiling the guest can fill rather than space the host sets
#: aside.
#:
#: **Raising it is the second half of a growth, never the first.** A libvirt
#: volume has no update path, so the running disk is grown on the host —
#: `truncate`, `virsh blockresize` and a reboot of the worker — and this
#: constant is raised after it, in the same sitting, so the declaration never
#: states more than the file has (physical/homelab-host.md §1). An edit here
#: plans nothing on the running disk: the disk ignores the stylesheet that
#: carries the number, and the next replacement creates the disk at it. Where
#: the two disagree, `HomelabHost` warns, naming both.
#:
#: **Lowering it makes no running disk smaller**, since Talos makes no
#: partition smaller: the disk's next replacement is what takes the lower size.
HOMELAB_DISK_GIB = 40

#: The host bridge the worker's tap joins, which bridges the cluster VLAN's
#: tagged subinterface. A second bridge on purpose: the existing `kvmbr0`
#: enslaves the IoT VLAN, which is where the Home Assistant domain belongs and
#: where a cluster node does not (physical/homelab-host.md §2).
HOMELAB_BRIDGE = 'kvmbr1'

#: The directory the libvirt pool points at, holding the worker's disk image
#: and its seed. A convention rather than a setting because both sides have to
#: name the same path: this program declares the pool, and the host's own
#: configuration management creates the nodatacow subvolume under it
#: (physical/homelab-host.md §4). An operator who changed one alone would have
#: a pool over a directory nobody prepared.
HOMELAB_STORAGE_DIR = '/var/lib/libvirt/kluster'

#: The directory the second libvirt pool points at, holding the worker's pool
#: disk alone: `volumes/` inside the ZFS dataset `fast/kluster` on the PM983,
#: not the dataset's mountpoint. The directory exists only while the dataset is
#: mounted, so once the pool is defined, an unmounted `fast` leaves the pool
#: and the worker down rather than a new disk written onto the root
#: filesystem. The run that defines the pool builds the directory wherever it
#: is, so that run needs the dataset mounted first. A convention for the
#: reason `HOMELAB_STORAGE_DIR` is one: this program declares the pool, and the
#: host's change-set creates the dataset and the directory
#: (physical/homelab-host.md §1, §4).
HOMELAB_POOL_DISK_DIR = '/var/lib/libvirt/kluster-fast/volumes'

#: The pool disk's capacity, in GiB: every claim the worker holds through the
#: migration at its declared size, each backed claim's size once more and its
#: destination's cache, and the thin pool's metadata beside them, so that the
#: disk is at its end-state size before the waves (physical/homelab-host.md
#: §1; migration.md §0 rule 4). With every claim of `local` the migration
#: declares on the worker, the cloud nodes holding none, that comes to 171 GiB:
#:
#: - 29 for the backed claims, and 12 for the caches of their copies;
#: - 16 for immich's models, 24 for jellyfin's cache;
#: - 34 for the metrics stores and the log store;
#: - 7 for the databases, and 7 for the ones their drills restore;
#: - 29 for the backed claims once more, and 12 for the caches of the restores;
#: - 1 for the thin pool's metadata.
#:
#: The file is sparse, and the dataset's reservation
#: is what makes this length a promise the host keeps: it covers the whole
#: length and 1 %, and is raised before this constant is
#: (physical/homelab-host.md §1).
HOMELAB_POOL_DISK_GIB = 210

#: The serial the pool disk presents to the guest, and the one fact by which
#: Talos finds it: the domain's stylesheet writes it on the disk, and the
#: worker's raw volume selects the disk whose serial it is. A name rather than
#: a position, so the selector holds whatever other disks the domain carries
#: (declarative/physical.md §2, §3).
HOMELAB_POOL_DISK_SERIAL = 'kluster-pool'


@dataclass(frozen=True, kw_only=True)
class PciAddress:
    """A place on a machine's PCI bus, its four parts as numbers.

    Its text is what `lspci -D` prints, `<domain>:<bus>:<slot>.<function>`,
    every part in hexadecimal. A part outside the range PCI gives it is
    refused.
    """

    domain: int
    bus: int
    slot: int
    function: int

    def __post_init__(self) -> None:
        for part, limit in (('domain', 0xFFFF), ('bus', 0xFF), ('slot', 0x1F), ('function', 0x7)):
            if not 0 <= getattr(self, part) <= limit:
                raise ValueError(f'the {part} of {self!r} is outside 0 to {limit:#x}')

    def __str__(self) -> str:
        return f'{self.domain:04x}:{self.bus:02x}:{self.slot:02x}.{self.function:x}'


@dataclass(frozen=True, kw_only=True)
class PciDevice:
    """A PCI device, by what it is and by where it sits.

    `identifier` is its vendor and device, `<vendor>:<device>`, and names it in
    any slot.
    """

    identifier: str
    address: PciAddress


#: The card the worker holds, the Arc A380's display function: the host binds
#: it to `vfio-pci` by its identifier at boot, and the worker's domain takes it
#: by its address, `0000:03:00.0` (physical/homelab-host.md §3). The two are
#: facts of one card, and the host's change-set carries the identifier too, so
#: another card is a change here and there in the same sitting.
#:
#: **A card added to the host, removed or moved can renumber its bus**, so the
#: address is read again with `lspci -Dnn` after any such change. At an address
#: that no longer holds a device on `vfio-pci`, the domain does not start.
HOMELAB_GPU = PciDevice(identifier='8086:56a5', address=PciAddress(domain=0x0000, bus=0x03, slot=0x00, function=0x0))

#: The host's SSH host key, pinned. It is code rather than configuration for
#: two reasons: a public key is not a secret, and a pin typed in beside the
#: client credential could be replaced by whoever could already replace the
#: credential. Stored in the installation's `authorized_keys` form — the bare
#: `ssh-ed25519 AAAA…` blob, no host name in front of it
#: (`providers/device_files/ssh.py`) — so the address it is written against is
#: decided where the session is dialed rather than carried around with the key.
HOMELAB_HOST_KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIHV/ogdnUUf2j2DIffv86Ra43SS672UCZt3kXSvs6FF'
