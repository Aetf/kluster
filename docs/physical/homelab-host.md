# Physical Design: the Homelab Host & Worker VM

The system design of the homelab side's physical layer: how the worker
VM is shaped on the host (disk, network, GPU), and what the host
itself must provide. Sizing and the host inventory live in
[cluster/nodes.md](../cluster/nodes.md) §4; how these resources are
*declared* (pulumi-libvirt mechanics) lives in
[declarative/physical.md](../declarative/physical.md) §3.

> **Status**: designed 2026-08-23 (as declarative/physical.md §3),
> extracted to this topic 2026-08-24. The declaration side is written:
> `src/kluster/components/homelab/` declares the storage pool and
> the worker's system disk, pool disk, seed and domain, and nothing else on
> this host — the
> HAOS domain beside it belongs to the host's own configuration
> management (declarative/physical.md §3). The host side is in place too:
> §4's change-set is applied, so the cluster VLAN and its bridge, the
> ZFS dataset, the libvirt service user, the NFS exports and the
> HAOS domain's XML are all live, and so is §4's overlay whitelist,
> which the change-set carries as a drop-in of `zerotier-one.service`.

## 1. VM disks: raw sparse files on `fast`, virtio-blk

The worker has two disks, beside the read-only seed. Its **system disk**
carries Talos and EPHEMERAL, and its **pool disk** every claim of `local`
on the worker. All three are files on `fast`, the ZFS pool on the PM983,
beside the legacy cluster's datasets until Wave F (below), and the worker
writes nothing to the host's root disk. The PM983's DRAM and power-loss
protection carry the synchronous writes, which the root's DRAM-less Samsung
980 would share with every other writer on the host. `nas`, the HDDs in the
JBOD, is the bulk tier the worker reaches over NFS (§5). nodes.md §4.1 is
the inventory, with what each is for.

-   **Sparse raw files in a dataset of their own**, `fast/kluster`,
    mounted at `/var/lib/libvirt/kluster-fast`, with the one libvirt pool
    over `volumes/` inside it (`HOMELAB_VOLUMES_DIR` in
    `kluster.conventions.homelab`). Not a ZFS volume: the program's libvirt
    provider declares a pool of type `dir` or `logical` alone, so a file
    keeps a disk's creation, protection and replacement in `physical`
    (declarative/physical.md §3), and the host sees a file rather than a
    block device whose partitions, the guest's physical volume among them,
    the host's LVM could scan. The pool's directory is one inside the
    dataset rather than its mount point, so it exists only while `fast` is
    mounted. Once the pool is defined, an unmounted `fast` leaves it
    inactive: the pool does not start, nor does the worker, and a
    `physical up` fails at the pool rather than writing a new disk onto the
    root filesystem. The run that defines the pool is the exception: the
    provider builds a `dir` pool it defines, and the build makes the
    directory wherever it is, so that run is made with `fast/kluster`
    mounted and `volumes/` in place (§4), which
    `zfs get mounted fast/kluster` and the directory show.
-   **Raw, not qcow2**: ZFS allocates a file's blocks as they are written,
    so qcow2's allocation layer buys nothing but indirection. Each disk is
    created at its declared length with an allocation of zero. The pool
    disk is created empty. The system disk is created *from* the Talos
    image, which the provider uploads into its head
    (declarative/physical.md §3), and Talos creates STATE and EPHEMERAL
    past the image at first boot, EPHEMERAL across the rest of the disk. So
    the `physical up` that creates the worker passes day 1's health gate on
    the disk as created, with no step on the host and no reboot, and every
    replacement of the disk, a whole-cluster rebuild's included, is created
    the same way.
-   **The dataset inherits the pool's properties**, all but those
    that §4's command sets: 16 KiB records, which divide the thin pool's
    64 KiB chunk, `lz4`, under which a record of zeros is stored as a
    hole, so the zeroing of each new chunk takes no space, and
    `sync=standard`. It takes no snapshot but for a window's, which ends
    with the window (operations.md §3.2): nothing on the host snapshots
    `fast`, and a snapshot pins every block the guest frees. It takes what
    the disks hold out of `fast` at once, and leaves the reservation whole
    for the claims' writes.
-   **The dataset reserves both disks' whole length and 1 %, at every
    length** (`refreservation`; 303 GiB for 40 GiB and 260). ZFS allocates
    a file's blocks only as they are written, and QEMU pauses the guest
    when the host refuses a write for space, so without the reservation
    the legacy cluster's unbounded `fast/storage` could stop the whole
    worker. The 1 % covers the block pointers of every record the guest
    can address, and the seed. The dataset takes no quota: the disks'
    lengths already bound what it references. The legacy etcd keeps its own
    `reservation=8G` against every other dataset, this one included.
-   **The dataset takes no direct write** (`direct=disabled`), since one
    can be lost. QEMU opens each disk's file with `O_DIRECT` (`cache=none`,
    below). Under the default, `direct=standard`, a write of whole records
    goes to the disk past the ARC, straight from the guest's memory
    (`zfsprops(7)`), and QEMU pads every smaller write of the guest to
    whole records (the disks' sectors, below). ZFS checks each such write
    against its checksum before it commits the block, and answers `EIO`
    where the buffer changed on the way (`zfs(4)`,
    `zfs_vdev_direct_write_verify`, on by default on Linux). A guest may
    change a page that it is writing out. QEMU pauses the guest for want
    of space alone and passes it any other error, so the whole write is
    lost, the pages that did not change included, and a program in a pod
    that never calls `fsync` is not told. With `direct=disabled`, ZFS
    copies the write into the ARC and writes its own copy, which the guest
    cannot change.

    `zfs get direct fast/kluster` on the host shows the property, and
    `grep direct_write_count /proc/spl/kstat/zfs/fast/iostats` shows its
    effect. The count is the whole pool's: while it stands still, nothing
    writes to `fast` direct, and one that moves does not name the dataset.

    A write lost this way is an I/O error on a write to the disk in the
    guest's kernel log. On the host, `sudo zpool events` lists a
    `dio_verify_wr` for it, and `zpool status -d fast` counts it in the
    `DIO` column, beside reads that failed the same check. An import of
    the pool and a `zpool clear` set the column to 0. One that reads 0,
    with neither since the error, means another cause.
-   **The disks' capacities are declared.** The system disk's is
    `HOMELAB_DISK_GIB`, sized by nodes.md §4.2's rule. The pool disk's is
    `HOMELAB_POOL_DISK_GIB`: every claim the worker holds at its declared
    size, each backed claim's size once more and its destination's cache,
    the scratch of the neighboring project's CI runners, and the thin
    pool's metadata.
-   **A growth of either disk raises the reservation first, then the file,
    then its constant**, in one sitting, so the declaration never states
    more than the file has, and the file no more than the host keeps. On
    the host, with `<both>` the two lengths, the new one among them, and
    1 %:

        sudo zfs set refreservation=<both>G fast/kluster && zfs get refreservation,available fast/kluster
        sudo truncate -c -s '><length>G' /var/lib/libvirt/kluster-fast/volumes/<file> && stat -c %s /var/lib/libvirt/kluster-fast/volumes/<file>

    ZFS refuses a reservation the pool cannot keep. The `truncate`
    lengthens the file and writes nothing, the `>` keeps it from ever
    shortening one, whatever the number, and `-c` from making one under a
    wrong name. The running worker sees neither.
    `sudo virsh -c qemu:///system blockresize kluster-worker <device>
    <length>G` shows it the new length, `vda` being the system disk and
    `vdc` the pool disk, and Talos grows EPHEMERAL or the raw volume into
    it at the node's next boot: a volume grows on its way to being mounted,
    and Talos does not take up a mounted one again. So a growth ends in
    `mise x -- talosctl -n <worker> reboot`, from the root of the checkout.
    **A run that replaces the domain stands for both**, the new domain
    opening the file at its new length, so a growth that rides a window
    (operations.md §3.2) is the two commands above, ahead of the run. In a
    window whose run makes the change, the constant is merged ahead, and
    the run warns until a refresh has read the grown file.

    A disk ignores the capacity it reads back and the stylesheet that
    states the declared one, so raising the constant plans nothing on the
    running disk, and the next replacement creates the disk at it. Where
    the two disagree, the `physical` run warns, naming both, as fresh as
    the last refresh.
-   **What grows on the pool disk by hand is what is built on its
    partition**, the volume group and its thin pool: operations.md §12.3,
    "The pool on a grown disk". Talos grows the partition and nothing on
    it, `TopoLVM` makes and grows volumes in the pool it is given and never
    the pool, and the container that builds the pool leaves one it finds as
    it is (cluster/storage.md §3.4). Until then the new room is offered to
    no claim.
-   **A running disk does not shrink.** Talos makes no partition smaller,
    and a shorter file would cut away the last partition's tail and the
    partition table's copy at the disk's end. So a lowered
    `HOMELAB_DISK_GIB` waits, under the same warning, for the disk's next
    replacement, which a rebuild of the worker makes (operations.md §3.2)
    and a rebuild of the cluster as well (operations.md §3.5). The pool
    disk's next replacement is the cluster's rebuild alone.
-   **virtio-blk with `cache=none` and `discard=unmap`, and for the pool
    disk 4 KiB sectors and a serial.** `cache=none` opens the file with
    `O_DIRECT`, and passes the guest's flush to the host as an `fdatasync`
    of the file.
    With `direct=disabled`, ZFS takes each request through the ARC and
    drops the buffer after use, so the ARC keeps no second copy of what
    the guest caches. `zfsprops(7)` says that `disabled` ignores the
    flag, but in the source the flag still marks the request as one whose
    buffer is not kept
    ([`zfs_setup_direct`, 2.4.5](https://github.com/openzfs/zfs/blob/zfs-2.4.5/module/zfs/zfs_vnops.c#L251-L311),
    and `DMU_UNCACHEDIO`, which `zfs_read` and `zfs_write` set from it).
    A cache mode that opens the file without `O_DIRECT` would have the ARC
    keep that second copy.

    The pool disk presents 4096-byte logical and physical sectors, the
    alignment QEMU takes for the disk's file under `direct=disabled`, so
    QEMU pads no request of the guest. The system disk keeps the provider's
    512-byte sectors, in which the Talos image's partition table is laid
    out, so there QEMU pads a write of less than 4 KiB. It pads a write
    smaller than the alignment, reading the rest first, and under
    `standard` the alignment is the 16 KiB record
    ([`raw_probe_alignment`, QEMU 11.1.4](https://github.com/qemu/qemu/blob/v11.1.4/block/file-posix.c#L412-L514),
    [`zfs_get_direct_alignment`, ZFS 2.4.5](https://github.com/openzfs/zfs/blob/zfs-2.4.5/module/zfs/zfs_vnops.c#L1327-L1363)).
    QEMU reads the alignment as it opens the file, so a change of `direct`
    is complete once the worker's domain has been stopped and started; a
    reboot of the guest does not open the file again. The pool disk's
    serial, `HOMELAB_POOL_DISK_SERIAL`, is what Talos finds the disk by
    (declarative/physical.md §2), and gives it
    `/dev/disk/by-id/virtio-kluster-pool` in the guest. What a file
    deleted in the guest held is discarded down to the disk's file,
    where QEMU punches a hole, ZFS frees its records, and the pool's
    `autotrim` returns them to the PM983. A volume of the thin pool
    deleted whole is not discarded: the thin pool has its space back and
    gives it out again, and the pool disk's file stays at the size it had
    reached.
-   **They share the PM983 with the legacy cluster until Wave F**, and
    nothing on the host meters one against the other: ZFS issues the
    writes from its own threads, which no I/O weight reaches. The
    legacy etcd's WAL fsync latency is the reading that shows the
    sharing.

## 2. VM network: a dedicated cluster VLAN on a second host bridge

The *mechanism* is copied from the HAOS domain exactly — a
systemd-networkd Linux bridge + virtio NIC tap — but neither existing
network is the worker's. `kvmbr0` enslaves the **IoT VLAN**
(192.168.90.0/24), where HAOS belongs with its devices; the host's own
untagged **server LAN** (192.168.80.0/24 — the host address, the NAS
serving) is a shared population the cluster node has no business
joining. Cluster nodes get a network of their own: **VLAN id 7,
192.168.70.0/24, statically addressed, with no DHCP server on it**.

The isolation is the point. Every network in the UDM's LAN zone reaches
every other but where a row says otherwise (gateway.md §4.1), so whatever
is to be kept from a node on the server LAN takes a row of its own; a
node on its own VLAN is in a zone that the home reaches only as the
gateway's rows allow (gateway.md §4.2). Subnet numbering
follows the site addressing convention recorded in gateway.md §1.

The host's wired link is its onboard NIC, which the host reports as
`enp11s0`. The host's network files match that NIC by its permanent MAC
rather than by its name: a predictable name encodes the PCI bus number,
which moves whenever a card is added or moved, and the MAC does not. The
name is therefore a reading of the host as it stands, and neither the
host's configuration nor this repository depends on it.

So the host network config (aconfmgr-managed systemd-networkd) gains
three things, in the same change-set that installs the libvirt
resources (§4):

-   a tagged VLAN interface named **`kluster`** (VLAN id 7 on the
    physical NIC; netdevs carry semantic names on this site, as the
    IoT VLAN's `iot` does). The path carries it: the host reaches the
    UDM's port 8 through an unmanaged rack switch, the port's profile
    allows all tagged VLANs with the server LAN as its native network,
    and the HAOS domain's own tagged VLAN over `kvmbr0` already proves
    802.1Q frames cross the unmanaged switch intact;
-   **`kvmbr1`, a bridge over `kluster`**, which the worker's tap
    joins. The physical NIC itself is untouched and keeps carrying the
    host's untagged 192.168.80.x address, so nothing moves and there is no
    connectivity break to schedule;
-   a **host leg in the VLAN: 192.168.70.2 on `kvmbr1`**. This host is
    the NAS, and without a leg every NFS read by a VM one bridge away
    would hairpin out to the UDM and back for both directions of every
    packet. With it, host↔worker storage traffic stays on the box.
    The leg takes a SLAAC address from the VLAN's advertisement and no
    resolver: the wired link is the host's one source of DNS, set in
    the same aconfmgr network files.

A real bridge, **not macvtap**: macvtap trades away host↔guest
connectivity for zero host-network reconfiguration (frames from the
host's own IP on the parent NIC can't hairpin back to a macvtap VM
through an ordinary switch), and host↔VM is load-bearing here — NFS
from the NAS role into the cluster, talosctl/management sessions from
the host. Off-host traffic (the UDM's FRR session, LAN clients) would
be fine either way; it is specifically the host side that macvtap
severs. HAOS itself runs tap-on-bridge today (verified 2026-08-23:
`vnet0` is a tap slaved to `kvmbr0`), so "copy the HAOS mechanism" and
"real bridge" are the same statement.

Addressing inside VLAN 7: **`.1` is the UDM's gateway address, `.2` the
host leg, and nodes run from `.10`** — the worker is **192.168.70.10**.
The v4 address is **static in the Talos machine config**, both because
the UDM's FRR names it as a BGP neighbor and because on day 1 apid has
no way to discover an address it was not told; with no DHCP on the VLAN
there is no lease, reservation or pool to reconcile it against. v6 is the SLAAC
GUA from the UDM's RA on this network (architecture.md §3.5's
qbittorrent path expects that GUA).

**The host leg answers the worker on thread-dashboard's port, 8480.**
thread-dashboard stays a service of the host (nodes.md §4.1), and its
name is a row of the exposure census that names a device, the leg on
that port (`conventions.routes.EXPOSURES`, `thread`), so the relay on
the worker dials it across `kvmbr1` and never leaves the box. A firewall
or a listener on the host that admits the server LAN and not the
cluster VLAN breaks the name.

**The worker's MAC is declared, `52:54:00:07:00:0a`**
(`conventions.HOMELAB_NODE_MAC`), on the domain's one interface,
because addresses are derived from it. The kernel forms the worker's
link-local from it, `addr_gen_mode` being EUI-64 — the kernel's
default, which Talos and this machine configuration leave alone — and
the gateway routes the `lan` pool's IPv6 VIPs through that link-local
(gateway.md §1.3); the SLAAC GUA's interface identifier is the same
EUI-64. A MAC the provider generated would change with every replacement
of the domain, and those routes would point at an address nothing holds.
It is in QEMU's locally administered range `52:54:00`, and no other
guest on the host carries it. The provider applies a declared MAC when
it creates or replaces the domain and changes no bridge interface's MAC
in place. The rule is general: **a guest whose link-layer-derived
address a declaration depends on declares its MAC, and a next hop on a
shared link is the neighbor's link-local, derived from that MAC.**

## 3. GPU: the A380, passed through to the worker

The host has two GPUs, and the worker gets the discrete one:

-   **The Arc A380** (DG2, `8086:56a5`) at `0000:03:00.0`, alone in
    its `iommu_group` (23), is the device passed through. Its HDMI audio
    function, `0000:04:00.0` (`8086:4f92`), is a PCI device of its own
    outside that group, and it stays with the host: VFIO takes a whole
    group, not a whole card, so nothing requires it, and the worker has
    no use for HDMI audio.
-   **The UHD 770 iGPU** at `0000:00:02.0`, alone in group 0, stays
    with the host as its BIOS primary display, and that is a
    requirement rather than a leftover. With the firmware console on the
    A380, `simpledrm` leaves a dangling
    `/dev/dri/by-path/pci-0000:03:00.0-platform-simple-framebuffer.0-card`
    link, a GPU device plugin serving that card maps it into containers,
    and containerd fails them with `CreateContainerError`. With the
    console on the iGPU, as it is, `simpledrm` leaves the same kind of
    link under the iGPU's address,
    `pci-0000:00:02.0-platform-simple-framebuffer.0-card`, which points
    at `card0`, and at nothing on a boot where the iGPU does not take
    that name, the A380 being on `vfio-pci`. A plugin maps every
    by-path entry under the address of the card it serves, so one that
    serves the iGPU runs with its by-path mounts off, or its containers
    fail the same way on such a boot. Keeping the iGPU costs nothing:
    it idles in RC6 at about zero watts, so disabling it in the
    firmware would save nothing either.

**The worker's domain takes the card by its address.** The domain
carries one PCI hostdev at `conventions.HOMELAB_GPU`'s `address`, which
the domain's stylesheet writes (declarative/physical.md §3), and the
guest's own `i915` drives it. The Talos schematic carries the two
extensions that takes, and they are part of the image, so a new disk
boots with them:

-   `siderolabs/i915` is the driver and its firmware: the `i915` kernel
    module, and the whole `i915/` directory of `linux-firmware`, which
    at the pinned Talos holds the three blobs DG2 loads
    (`dg2_dmc_ver2_08.bin`, `dg2_guc_70.bin`, `dg2_huc_gsc.bin`).
-   `siderolabs/mei` is the path the last of those, the media firmware,
    loads and authenticates through. On DG2 the card's GSC does both,
    and `i915` reaches the GSC through the `mei-gsc` and `mei_pxp`
    kernel modules, which this extension carries.

**The host binds the card, and a start of the domain never does.** The
hostdev is unmanaged (`managed='no'`). A managed one has libvirt detach
whatever device sits at the address from its driver when the domain
starts, and a card added to the host or moved can renumber the bus, which
can leave a storage controller at that address. Unmanaged, the domain
starts only while the device at the address is on `vfio-pci`, and
otherwise libvirt refuses the start and leaves the device alone. The
host's half is the bind, made at boot by the card's vendor and device,
which no slot changes (§4). The address is read again, with
`lspci -Dnn`, after any change of the host's cards.

**What a start of the domain needs of the host** is therefore the card on
`vfio-pci`, which `lspci -nnk -s 03:00.0` shows as the kernel driver in
use, and 64 GiB of memory, all of it at once: a domain that holds a PCI
hostdev has its whole memory locked when it starts (cluster/nodes.md
§4.1). Two occasions start it anew:

-   **A run that replaces the domain**, a rebuild of the whole cluster
    (operations.md §3.5) among them, needs no step on a host whose card
    is bound. Deleting the old domain leaves the card on `vfio-pci`,
    since libvirt hands only a managed device back to the host, and the
    new domain takes it from there. The bind is read before the run
    starts, which in the deploy chain is before `up-physical` is
    approved (operations.md §3.2), because the run deletes the old domain
    before it starts the new one, and a card on another driver fails the
    run with no worker. `drill rebuild` reads it in its step 0, before
    it stops anything, and again in its step 5, ahead of the `up` that
    deletes the old domain, in a run after an actual loss as in any
    other. It reads which device is at the address, and its driver. Ahead
    of any other run that replaces the domain, such as those of
    operations.md §3.2, it is read by hand, with the command above.
-   **A restart of the host** needs the bind made before libvirt starts
    its `autostart` domains, which §4's change-set does in the host's
    early-boot image, ahead of `i915`. Where `i915` has the card
    instead, the domain stays down, nothing on the host tries it again,
    and `NodeNotReady` reports the worker (operations.md §3). The host's
    own stop needs the worker shut down rather than saved: a domain that
    holds a PCI hostdev cannot be saved, so the host's `libvirt-guests`
    runs with `ON_SHUTDOWN=shutdown` (`roles/kvm-homelab.bash` in the
    host's configuration management).

**Where the device at the address is not the card**, or there is none,
nothing is bound there, and `lspci -Dnn` is searched for the card's
`8086:56a5`. Where it finds the card, a change of the cards renumbered the
bus, and `HOMELAB_GPU`'s `address` moves to where the card is, merged
ahead of any run. Where it finds none, the card is off the bus, failed or
loose in its slot: the card is what is put right, and no address changes.

**Where the card is not on `vfio-pci`**, on another driver or on none, it
is bound first, on the host, with `sudo` or as a member of the `libvirt`
group, as every `virsh` command here is run:

    virsh -c qemu:///system nodedev-detach pci_0000_03_00_0

What follows depends on what left the worker down:

-   **After a restart of the host**, the domain is the one `physical`'s
    state holds, and it is started:

        virsh -c qemu:///system start kluster-worker

-   **After a run that replaced the domain and failed at its start**, the
    domain on the host is not started by hand. `physical`'s state does
    not hold it, so it would serve while every later run failed. It is
    removed and the run continued, as operations.md §3.2 gives it under
    "A run that deleted the old domain and left no worker".

A bind made by hand lasts until the host's next boot, so the change-set
is what is repaired after it.

**Handing the card back to the host** depends on the boot, and is done
only with the worker's domain gone or declared without the hostdev. On a
boot that began with `i915` on the card, `nodedev-reattach` with the same
name hands it back to `i915`. On a boot that made §4's bind, the card
returns to `vfio-pci`, and the host has it again after the change-set is
reverted and the host restarted.

**The legacy cluster has the iGPU.** Its device plugin offers the UHD
770, with its by-path mounts off, so the stale link above reaches no
container. What runs there, and until when, is migration.md §2's, under
Wave C.

## 4. Host preparation: one aconfmgr change-set

A prerequisite the Pulumi program assumes rather than manages (the
host is not a Pulumi target; the same boundary as the NAS role). Its
contents, so nothing is discovered mid-bootstrap:

-   the `kluster` VLAN interface, the `kvmbr1` bridge over it, and the
    host's own 192.168.70.2 leg on that bridge (§2) — the physical NIC
    and its untagged address are left alone;
-   the worker's dataset `fast/kluster` and its `volumes/` directory
    (§1), and nothing beyond the directory: the libvirt storage pool that
    points at it is the program's, declared against that path
    (declarative/physical.md §3), and a pool defined here as well is a
    pool the first apply finds already defined, which fails the run
    rather than converging on it. ZFS datasets are made by hand and
    recorded in the change-set as `# MANUAL:` lines, which
    `zfs-mount-generator` then mounts from the pool's list cache, and
    this one is a line the operator runs once, before the `physical up`
    that defines the pool (§1):

    ```
    zfs create -o mountpoint=/var/lib/libvirt/kluster-fast -o refreservation=303G -o direct=disabled fast/kluster && install -d -m 0755 /var/lib/libvirt/kluster-fast/volumes
    ```

    Every other property is the pool's. The `refreservation` follows
    the disks' lengths (§1), and a growth raises it on the host before
    anything else. `direct=disabled` keeps a write of the guest from being
    lost (§1). The directory's mode is `0755`, and the pool names none:
    the system instance runs QEMU as `libvirt-qemu`, not as root, so the
    search bit for others is what lets QEMU reach an image in the
    directory. What keeps the worker's secrets to their owner is each of
    its volume files, `0600` by declaration, owned by root and handed to
    QEMU's account when libvirt starts the domain (declarative/physical.md
    §3). The comment on the `fast` pool in the host's own file, which says
    what writes to that disk, names the worker's disks beside the legacy
    cluster's state;
-   **the dataset of immich's library**, `nas/immich`, mounted at
    `/mnt/nas/Immich` in the export (§5), made by hand and recorded the same
    way:

    ```
    zfs create -o mountpoint=/mnt/nas/Immich nas/immich
    ```

    Every other property is the pool's. The mount point is stated because an
    inherited one would be `/mnt/nas/immich`. The library is a dataset apart
    for its snapshots: one of the pool's root dataset would keep every
    deleted download as well. operations.md §10.7 moves the library onto it;
-   **its snapshots**: `sanoid`, by one policy in `/etc/sanoid/sanoid.conf`
    and the package's `sanoid.timer`, which runs every 15 minutes, takes the
    snapshot that is due and prunes what the policy no longer keeps:

    ```
    [nas/immich]
            hourly = 0
            daily = 30
            monthly = 3
            yearly = 0
            autosnap = yes
            autoprune = yes
    ```

    The first zero is stated because the package's defaults keep 48 hourly
    ones.
    The service runs in UTC, so a daily snapshot is taken at the first run
    from 23:59 UTC on, and a monthly one as the month begins. They are named
    `autosnap_<date>_<time>_daily` and `…_monthly`, and `sanoid` prunes only
    names of that form, so a snapshot taken by hand stays until it is
    removed by hand (operations.md §10.8). Daily and not hourly, since a
    snapshot an hour would add only the files that came and were destroyed
    within one day. A snapshot holds no more space than what was deleted or
    written over since. `sanoid` takes no part in `fast`, nor in any other
    dataset of `nas`;
-   the **HAOS domain's own definition** — its full XML, the file a
    host-side `virsh define` restores the machine from. This program
    declares nothing about that domain (declarative/physical.md §3), so
    the change-set is where it is versioned and where the disk path it
    names is kept in step with the directory its image is in, the
    nodatacow subvolume `/var/lib/libvirt/kluster` on the root btrfs,
    which the change-set creates at the mode of the directory above.
    The MAC its
    interface carries is the one `conventions.site.HOME_ASSISTANT`
    declares, and both of Home Assistant's addresses follow it — the
    controller's reservation and the EUI-64 ULA (gateway.md §4.2) — so
    it is §2's rule applied to a guest this program does not declare,
    and a change to it in the XML moves both;
-   a **dedicated service user** and its SSH identity for the libvirt
    provider (`qemu+ssh://` over the CI ZeroTier join), declared like
    every other system account in the change-set — a `systemd-sysusers`
    entry plus the key — and a member of the `libvirt` group and no
    other. Note that `libvirt`-group access is root-*equivalent* in
    effect — domain XML can map any host device or disk — so this
    identity is guarded at the same tier as the UDM key, not as an
    unprivileged account. The private half is a `physical` config
    secret (credentials.md §3); creating and installing it is
    aconfmgr's, and pasting it into that config is the only step on the
    cluster's side;
-   the NAS NFS exports extended to the worker's VLAN-7 address,
    192.168.70.10 — scoped to that host, and served over the host leg
    rather than the untagged LAN: its entry on `/mnt/nas`, and a line of its
    own for `/mnt/nas/Immich`, to that address alone, with the same options and
    `mp` (§5):

    ```
    /mnt/nas/Immich 192.168.70.10(rw,async,no_subtree_check,all_squash,anonuid=1000,anongid=10000,mp)
    ```

-   the overlay's **whitelist**: a member that serves from a home
    subnet accepts from the controller only the overlay's own prefix,
    `allowManaged=10.144.0.0/16` in
    `/var/lib/zerotier-one/networks.d/<network id>.local.conf`
    (gateway.md §2.2). The change-set declares it as
    `etc/systemd/system/zerotier-one.service.d/kluster-allow-managed.conf`,
    registered in the host's role script: an `ExecStartPre=` that, before
    every start of the service, holds every network the daemon joins at
    that start to the prefix. Those are the networks that have an
    `<network id>.conf` in that directory. For each, it puts the line into
    the network's `<network id>.local.conf`, keeping every other line, and
    creates the file where there is none. So no id is written down, and a
    network the host has never been on is held to the prefix from its first
    start. The host joins one by an empty `<network id>.conf` placed while
    the service is stopped, since a join through the client brings the
    network up on its defaults. The host sits on the server LAN and the
    cluster VLAN and serves the other home subnets from them, and it is
    the way into the LAN while the gateway's ZeroTier machine is down
    (gateway.md §3), so its paths to the home stay on the LAN rather
    than riding that machine. The census carries no route to the home,
    and the whitelist turns that into "this host cannot take one": the
    value is the overlay's own subnet, so the client keeps the host's
    address and refuses every other target: the default route, whatever
    `allowDefault` says, and any route added to the census by mistake. Two
    facts of the client decide how it is kept: the file is read when the
    network comes up, so a change takes a restart of `zerotier-one`; and
    every request to the service's own control endpoint for the network,
    which is what `zerotier-cli set` and a repeated `zerotier-cli join`
    send, rewrites the file with a boolean `allowManaged`, which erases
    the list. And the change-set does not track `/var`, so it cannot own
    the file itself. The drop-in is the answer to both: whatever rewrote the file, the
    next start of the service runs with the list, and nothing on the
    host sets the network's options through the client. The list holds
    no IPv6 prefix, and the client holds assigned addresses to it as
    well as routes, so the host keeps no IPv6 address on the overlay,
    and the network assigns none anyway (gateway.md §2.2);
-   the overlay daemon's **ports and its port mapping**: the daemon
    binds its primary port, 9993, and a third port,
    `conventions.overlay.HOMELAB_PORT`, 9994, which it asks the
    gateway's NAT-PMP or UPnP service on the server LAN to map, the same
    number outside (gateway.md §4.2 rule 8 is the other half). The
    setting is the daemon's own `/var/lib/zerotier-one/local.conf`,
    which the change-set's `kluster-host` role writes through a
    `tmpfiles.d` line, since the change-set does not track `/var`:

    ```
    f+ /var/lib/zerotier-one/local.conf 0644 root root - {"settings":{"primaryPort":9993,"secondaryPort":9993,"allowSecondaryPort":false,"portMappingEnabled":true,"tertiaryPort":9994}}
    ```

    -   **`portMappingEnabled`** on binds a third UDP port and asks the
        gateway to map that one, never the primary or the secondary
        port. The daemon pushes the mapped address to its peers on each
        bind refresh, beside its bound addresses.
    -   **`tertiaryPort`** fixes the third port at `HOMELAB_PORT`.
        Unset, it is random and chosen again at each start, so no
        reading could name it.
    -   **`primaryPort`** is the daemon's default, stated, so the file
        names every port the daemon binds. It is the port the daemon
        binds first, and exits on rather than hunting for another. The
        gateway's own daemon holds the WAN address at 9993 toward the
        same roots, so the masquerade maps the host's primary flows to a
        port of its own choosing. That address is pushed to peers too,
        and no runner uses it.
    -   **`secondaryPort`**, equal to the primary, with
        **`allowSecondaryPort`** off, as on the gateway
        (gateway.md §1): no secondary port is bound at start, and the
        set value, never bound, keeps the daemon from binding a random
        one when it rebinds after an outage, a path that asks only
        whether that key is set.

    `f+` rewrites the file at every boot, ahead of `zerotier-one`, and
    the daemon reads it only at start, so a change takes a restart of
    the service, which drops the host's overlay for a few seconds and
    with it the libvirt session's path. Nothing on the host writes the
    file through the daemon's control API. The line's comment names
    `conventions.overlay.HOMELAB_PORT` and gateway.md §4.2 rule 8 as the
    other half, and a change to the port lands here first and in that
    constant second;
-   the **node exporter** the cluster reads this host through (§7): the
    distribution's `prometheus-node-exporter`, listening on the host's
    leg on the cluster VLAN alone, 192.168.70.2, at
    `conventions.HOMELAB_HOST_EXPORTER_PORT`, through a socket unit
    with `FreeBind=`, so it has its listener even when the leg comes up
    after it. It runs the collectors the rules read and no other:
    `btrfs`, `zfs`, `pressure`, `systemd`, `nvme` and `textfile`. The
    listener asks for no credential, since what it serves is no secret and
    an application's pods are kept off private addresses anyway
    (cluster/architecture.md §4.1);
-   the **kernel-log counter**: `kernel-log-counter.timer` runs a script
    every minute that counts two kinds of line in the current boot's
    kernel log, an NVMe command that timed out, by controller, and an OOM
    kill of the whole host. A kill at the memory limit of one service or
    container belongs to that workload and is not counted. The script writes the counts to
    `/run/kernel-log-counter/kernel-log.prom`, renamed into place, which
    the exporter's `textfile` collector serves. Each count covers one boot,
    so a reboot starts it again at 0;
-   the **snapshots' age**: `zfs-snapshot-age.timer` runs a script a minute
    after a boot and every 15 minutes, which writes when `sanoid` last took a
    snapshot of `nas/immich`, or 0 where it has none, to
    `/run/zfs-snapshot-age/snapshots.prom`, renamed into place, for the
    `textfile` collector as well, as
    `homelab_zfs_newest_snapshot_timestamp_seconds{dataset="nas/immich"}`. A
    snapshot taken by hand does not count. Where `zfs list` fails, so does
    the script, and it leaves the file as it was, whose age then says so
    (§7.6);
-   the **A380's bind to `vfio-pci`**, the host's half of §3: a
    `modprobe.d` line that gives `vfio-pci` the card's vendor and device,
    `8086:56a5`, and a soft dependency that loads `vfio-pci` ahead of
    `i915`. Both are in the early-boot image (`initramfs`) with the VFIO
    modules, because the host loads `i915` there, for its console on the
    iGPU. The bind is by identifier and not by address, so it holds in
    any slot, and it takes no other device: the iGPU and the card's audio
    function have identifiers of their own. The change-set's comment names
    `conventions.HOMELAB_GPU` as the other half, and another card is a
    change to both in one sitting. An edit takes effect at the host's
    next boot, once that image is made again.

## 5. NAS access from the cluster: NFS over the host leg

The VM boundary makes some cross-boundary mechanism mandatory: the
legacy cluster's pods ran on the host that *is* the NAS and reached the
data by `hostPath`, and a pod inside the worker cannot. Two candidates
cross that boundary, and **NFS is the one in use**:

-   **Maturity.** Talos grew virtiofs support (`ExternalVolumeConfig`)
    only in the 1.13 development cycle, and not under SELinux
    enforcing; the storage path everything media-shaped depends on does
    not ride a feature that new.
-   **Volume semantics.** An NFS volume is a *pod-level* mount with its
    access control on the export line; a virtiofs share is a
    *node-level* mount consumed through `hostPath`, and it couples the
    data path into the domain XML — growing the device is a domain
    redefine, i.e. a downtime window.
-   **Workload shape.** The NAS traffic is jellyfin, qbittorrent and
    immich originals — large sequential files. virtiofs's advantage
    (shared page cache, cheap metadata) lives in small-file territory
    this workload does not occupy, and virtio-net over an on-box bridge
    is not the bottleneck.

virtiofs remains the recorded alternative, with criteria: a measured
metadata bottleneck on NFS (an immich scan, say) *and* the Talos
support having aged through a stable minor.

NFS's theoretical portability — any node could mount the export — is
deliberately not available here, twice over: no route exists from a
cloud node to the host leg (KubeSpan does not carry that subnet, and
the leg itself has `IPForward=no`), and the export admits exactly
192.168.70.10. A pod that needs NAS data therefore schedules on the
worker, and opening a remote path would be an explicit design change
to both routing and the export — not a side effect of using NFS.

**The export is a tree with one dataset boundary in it.** Everything under
`/mnt/nas` is in the pool's root dataset but `Immich`, which is one of its own
(`nas/immich`, §4), and NFS serves a dataset only to a client that an export
of that dataset admits. So `/mnt/nas/Immich` has a line of its own, for the
worker alone:

-   **The worker finds the library by either way.** immich's volume names the
    path `/mnt/nas/Immich`. A pod that mounts the whole export, as that of
    `qbittorrent` does, reaches it too: the host serves NFSv4, under which a client
    crosses into every dataset that is exported to it (`exports(5)`, under
    `nohide`).
-   **A client on another network of the home, whose entry is on `/mnt/nas`
    alone, sees `Immich` as an empty directory.** One that needs the library takes an
    entry on its line. Over SMB nothing changes, since the share is read on
    the host.
-   **With the dataset not mounted, immich alone is without its files.** The
    line's `mp` exports the path only while a file system is mounted on it. A
    new mount then finds the empty directory that is under it, by the entry on
    `/mnt/nas`: immich does not start, for want of the files that mark its
    storage, and a mount of a directory inside it, as of `library`, waits. A
    mount from before waits as well, until the dataset is back.
-   **Without `mp`, a dataset that does not mount at a boot would take down the
    whole NFS server.** `nfs-server-generator` has the service require the mount
    of every path that is exported without it, so every volume on the NAS would
    wait. With it, the server starts after the local mounts, whatever came of
    this one.
-   **A new path in the root dataset takes no change to the export. A new
    dataset under it takes a line, with `mp`.**

## 6. How the program reaches the host: the libvirt session

The `physical` stack declares this host's resources over
`qemu+ssh://virt@<host>/system`, as the service user of §4. The URI is
**derived on every run, never recorded**: a URI in stack configuration
would carry file paths that exist only on the machine that wrote it,
and this program runs on a workstation and on a continuous-integration
runner alike. What configuration holds is the client key alone, read at
the line that builds the provider (declarative/physical.md §3); where
it lands on the machine running the program is this design's.

Two files are written into the checkout before the provider is
constructed, because the provider dials as soon as the engine
configures it and reads both by path: the **client identity**, `0600`
inside the `0700` `.credentials/` directory, and a one-line
**`known_hosts`** pairing the address dialed with the host key pinned
in `conventions`. The pin is a public key and is code rather than
configuration, for the same reason the gateway's is: whoever could
replace it could already replace the credential it guards, and a pin a
preview redacts is a pin nobody reviews.

**A refresh of this stack runs the program first.** A refresh builds
each provider from the provider's inputs in state, before the program
runs, so on its own it dials with whatever is at the two paths: nothing
on a continuous-integration runner or in any fresh checkout, and on a
workstation the files of its last run, which stop being the configured
identity once that rotates and the pinned host key once the pin moves.
`--run-program` puts the program first. `pulumi refresh --help` gives it
as "Run the program to determine up-to-date state for providers to
refresh resources", and `preview` and `up` take the same flag beside
`--refresh`, where "this only applies if --refresh is set". The program
writes both files before it builds the provider, and the refresh then
dials with the provider the program built. So every refresh of
`physical` carries the flag, wherever it runs: today the drift check's
(`.github/workflows/drift.yml`), the re-attachment of a node volume
(declarative/physical.md §6), and the repairs of framework/ci.md §3.2
and §3.3 when the stack they name is `physical`. No other stack builds a
provider that reads a file by path — each is built from values its
inputs in state carry whole — so a refresh of another stack needs
nothing on disk. A rebuild's refreshes of `k8s-base` and `apps` run the
program for the kubeconfig copy on `main` (operations.md §3.5, step 8).

**Both paths go into the URI relative to the checkout root.** The URI
is a provider input and therefore lives in state, so an absolute path
would put one machine's layout into a value every other machine then
diffs against — noise rather than danger, since `uri` does not force a
provider replacement, but a diff that can never be resolved on a stack
whose merge gate is a clean preview. The provider opens both values
without anchoring them, so a relative one resolves against the plugin
process's working directory: the project's `main` directory where a
project declares one, and otherwise the directory holding `Pulumi.yaml`.
This project declares no `main`, so the two coincide and both are the
checkout root — **adding a `main` later would move that anchor
silently**, which is why the caveat is written beside the code and not
only here. What a first run has to confirm rather than take from the
provider's source is that the plugin's working directory is the project
root on a continuous-integration runner too, not only on a workstation.

The transport is the *provider's* own, not libvirt's: the bridged
provider parses the URI itself and dials with Go's SSH client, and
`qemu+libssh://` and `qemu+libssh2://` are not implemented. So three
query parameters carry the whole session, in the provider's spellings
rather than OpenSSH's:

-   **`keyfile`** — the identity, read before anything an `~/.ssh/config`
    names.
-   **`knownhosts`**, one word. `known_hosts` is not a parameter the
    provider reads: it would be ignored, the run would fall back on
    `$HOME/.ssh/known_hosts`, and the session would verify against
    whatever that machine happened to trust.
-   **`sshauth=privkey`.** The default is `agent,privkey`, which would
    offer every key in a forwarded agent to a root-equivalent endpoint
    and make a runner and a workstation behave differently. Naming the
    method is the same rule the gateway's own session follows.

`no_verify` is never emitted: the provider treats it as set by its mere
presence — `no_verify=0` disables host-key verification just as well —
and an unverified first contact over the overlay would hand an
interposer a root-equivalent libvirt connection. A path containing a
`$` is refused outright rather than emitted, because the provider
expands environment variables in both values before opening them.

The hazard behind all of this, if the URI is wrong rather than merely
non-portable, is worse than a diff: a provider that cannot reach the
host reads every domain as absent and clears its id, so the next apply
proposes creating a machine that is already running.

**The two files are working files, not credential slots.** A slot is
durable, written once by a `credentials` command and read by later runs
(credentials.md §1); these two are derived from stack configuration by
the program itself on every run, owned by it and disposable. The
worker's seed image, which the program uploads into the pool
(declarative/physical.md §3), is a working file of the same kind in the
same directory, named relative to the checkout for the reason the two
paths above are. They live
under `.credentials/` anyway because that directory is the `0700`
boundary — the single answer to "what on this machine is secret" — and
a second git-ignored directory would be a second boundary to establish
and get right. Nothing here is produced by a command, so nothing should
go looking for the command that produced it.

**The directory is the stack's own**:
`.credentials/libvirt/<project>/<stack>/`. Every stack run from a
checkout reaches the same `.credentials/`, and each working file is
the last writer's — the identity and `known_hosts` are written over
whatever is at their paths, and the seed removes every seed beside it —
so two stacks sharing one directory would each dial with the other's
files and delete the other's seed. The project and the stack are names
the stack has on every machine and in every run, so the paths in state
keep one value wherever it runs, which a name unique to the run would
not.

The contrast with the gateway's own SSH session is worth stating,
because the two look alike and only one has this problem: the gateway's
private key is never written to disk. It goes from configuration into
the SSH library as bytes inside the provider's own process, so there is
no path to put in a resource input and nothing machine-specific to
diff. Where a mechanism allows it, that is the better shape.

## 7. What reads the host: the exporter's scrape and its playbooks

The cluster watches this host. vmagent scrapes the node exporter of §4 at
the host's leg, and the rules over it (`HOST_RULES` in
`kluster.components.monitoring.rules`) go out on the one alert channel
(cluster/architecture.md §4.3). Nothing on the host posts an alert about
the host. The scrape keeps the series the rules read and no other
(`kluster.components.monitoring.homelab_host`), and vmagent is held at the
home site for it, since no cloud node has a route to the leg.

**The rules fire before the worker stops.** The worker is a guest of this
host and the node of the home site, which alertmanager, vmagent and vmalert
are held at, so a failure that stops the worker also stops the readings. What reports it then is the
cluster's check-in, and operations.md §3 step 5 names the causes on this
host. A host that is down altogether is reported by nothing at home, the
residual operations.md §4 states of the host's own check-in. The loss of
`fast` stops the worker as it happens, since both its disks are there, so
its alert may never leave, and the check-in is what reports it.

**A host that is up and does not answer** is `ScrapeTargetDown` for the job
`homelab-host` (operations.md §6.4): every rule here is then silent. The
socket and the service behind it are read on the host with `systemctl
status prometheus-node-exporter.socket prometheus-node-exporter.service`,
and the leg with `ip address show kvmbr1`.

The commands below run on the host, those of `virsh` with `sudo` or as a
member of the `libvirt` group.

### 7.1 The root filesystem is running out of unallocated space

**`HostRootDiskFilling`**, `routine`: the root btrfs has kept less than a
tenth of its device unallocated for half an hour.

**`HostRootDiskRunningOut`**, `urgent`: it is under that tenth, and at the
rate of the last hour nothing is left within four, and that has held for ten
minutes. At zero no new chunk can be made, and a write fails with `ENOSPC`
once the chunks of its kind are full. QEMU then pauses Home Assistant's
machine at the next write its image needs new space for. The worker has no
file on this filesystem.

The urgent alert reads a rate, so it cannot tell a fill that goes on from a
fast burst that has just ended. A burst that ends under the tenth, or one
that starts there, can push after the writing has stopped, and the alert
then outlasts it by up to an hour.

What counts is *unallocated* space, not free space. btrfs hands its device
out in chunks, each for data or for metadata, and the free space inside a
data chunk serves no metadata, so `df` can show room on a filesystem that is
out of it.

1. **Read it**: `sudo btrfs filesystem usage /`. `Device unallocated` is
   the figure the alerts read. `Data` with its `Used` well under its `Size`
   is space a balance gives back, step 4.
2. **Is it still falling?** Read `Device unallocated` twice, a few minutes
   apart. If it stands still, the burst is over, and what is left is step 4,
   with no hurry. If it falls, `sudo iotop -oa` lists the processes that
   write, with what each has written since it started: stop the one that
   fills the disk.
3. **Free space.** What grows here is the package cache, build output and
   container images.
4. **Give the chunks back**, since a deletion alone leaves them allocated:
   `sudo btrfs balance start -dusage=10 /`, and then with a higher figure
   until the unallocated space is well over the tenth. A balance needs
   unallocated space to work in, so it starts at the emptiest chunks, and
   one with no `-dusage` filter rewrites every chunk and fails with
   `ENOSPC` on a full filesystem.
5. **A machine it paused** is resumed once there is space:
   `virsh -c qemu:///system domstate --reason haos` reads
   `paused (I/O error)`, and `virsh -c qemu:///system resume haos` retries
   the write.

### 7.2 A disk of the host stalls

**`HostDiskStalled`**, `routine`: in the last hour the kernel gave up
waiting for a command it had sent to an NVMe drive. The summary names the
drive by model and serial, and the reading says how many commands. What
waits on the drive waits as long as the command did: the Samsung 980 holds
the root filesystem with Home Assistant's image, and the PM983 the pool
`fast` with the worker's disks (§1).

1. **The kernel's lines**: `journalctl -k -b --grep 'nvme.*timeout'`. Each
   names the controller, and `grep . /sys/class/nvme/nvme*/serial` the
   drive that has its number in this boot. For an hour after a reboot the summary can name the wrong
   drive, since the numbers can move: `journalctl -k -b -1 --grep
   'nvme.*timeout'` reads the boot before.
2. **The drive's health**: `sudo smartctl -a /dev/<controller>`, for its
   media errors, its percentage used, its temperature and its firmware,
   which is held against the maker's current release.
3. **Replace the drive if stalls recur** on current firmware. One stall
   with a clean SMART log is watched. smartd mails what it finds by itself.

### 7.3 A ZFS pool is degraded, or missing

**`HostPoolDegraded`**, `routine`: the pool serves, with a disk of it
missing or failed.

**`HostPoolUnavailable`**, `urgent`, one alert for each
pool of `conventions.HOMELAB_HOST_POOLS`: for five minutes the host has
answered with that pool neither online nor degraded, because it is not
imported or has stopped serving. With `nas` gone, every workload that mounts
the NAS is failing (§5). With `fast` gone, so are both the worker's disks
(§1): the worker stops, and after a boot it does not start at all.

1. **Read it**: `zpool status <pool>`. `no such pool` is step 3.
2. **Degraded.** Disks that arrived late at a cold boot, listed as
   `UNAVAIL` and now present in `lsblk`, are taken back with
   `sudo zpool reopen <pool>`, which resilvers what they missed. A disk
   that is `FAULTED` or gone is replaced: `sudo zpool replace <pool>
   <old> <new>`.
3. **Not imported.** `sudo zpool import` lists what can be imported and
   which disks it misses. Disks that are all missing are the enclosure or its
   cable, before the pool. With the disks there, `sudo zpool import <pool>`
   brings it back. For `nas`, `findmnt /mnt/nas` and
   `findmnt /mnt/nas/Immich` then read `zfs`. For
   `fast` missing since the boot, what libvirt starts by itself has already
   been tried and failed, so start the storage pool on it and then the
   worker, in this order:
   `virsh -c qemu:///system pool-start kluster-fast`, then
   `virsh -c qemu:///system start kluster-worker`.
4. **`SUSPENDED`** is a pool that lost more disks than it can miss while in
   use. Its disks come back first, and `sudo zpool clear <pool>` then
   resumes it.
5. **The pool reads `ONLINE`** and the alert stands: the exporter's `zfs`
   collector is failing, which `journalctl -u prometheus-node-exporter`
   says.

### 7.4 The host is out of memory

**`HostMemoryPressure`**, `routine`: for fifteen minutes, every task on the
host that was not idle stood waiting for memory more than a tenth of the
time.

**`HostOutOfMemory`**, `routine`: in the last hour the kernel found no
memory at all and killed a process to go on. A kill at the memory limit of
one service or container raises neither: that limit is its workload's own.

1. **What was killed**: `journalctl -k -b --grep 'Out of memory'`.
2. **What uses it**: `ps -eo pid,rss,args --sort=-rss | head`, and
   `systemd-cgtop -m` by unit. The ARC gives way under pressure
   (cluster/nodes.md §4.1), so it is not what to stop. Stop or limit what
   is over what it should take.
3. **The guests**: `virsh -c qemu:///system list --all`. Both the worker
   and Home Assistant are single processes with large resident sets, which
   the kernel picks early. One that is `shut off` is started again with
   `virsh -c qemu:///system start <domain>`.

### 7.5 A unit of the host failed

**`HostUnitFailed`**, `routine`, one alert per unit: a unit of the system
manager has read `failed` for ten minutes. The operator's own user units are
not read here. Mounts, devices, scopes and slices are not either, since the
exporter leaves them out.

`systemctl status <unit>` and `journalctl -u <unit> -b` give the cause.
After the fix, `sudo systemctl restart <unit>` clears it. A unit whose run is
no longer wanted, such as a one-off that failed, is cleared with
`sudo systemctl reset-failed <unit>`.

### 7.6 A file of readings is not written

**`HostTextfileStale`**, `routine`, one alert per file, by the name of the
timer that writes it: the host answers, and the file was not written within
one and a half of the timer's periods, and that has held for a period and ten
minutes. The timer wrote nothing since the boot, it stopped, or the exporter
cannot read what it wrote. The alerts that read the file are then no longer to
be believed, and what they watch is read directly until it is back:

| Timer | File, and how often it is written | What it misleads, and where to read that |
| --- | --- | --- |
| the kernel-log counter, `kernel-log-counter` | `/run/kernel-log-counter/kernel-log.prom`, each minute | `HostDiskStalled` and `HostOutOfMemory` are silent, whether the file is gone or its counts stand still: the kernel log (§7.2, §7.4) |
| the snapshots' age, `zfs-snapshot-age` | `/run/zfs-snapshot-age/snapshots.prom`, every 15 minutes | `HostSnapshotStale` is silent where the file is gone. Where it stands still, so does the time in it, and the alert fires past 36 hours even while snapshots are taken: the dataset's snapshots (§7.7, step 1) |

With `<timer>` the name in the alert:

1. **The timer and its last run**: `systemctl status <timer>.timer
   <timer>.service`. A timer that is not active is started. A run that failed
   says why in `journalctl -u <timer>.service`, and past ten minutes it can
   raise `HostUnitFailed` too (§7.5). The snapshots' age fails where the pool
   `nas` or its dataset is not there, which is §7.3.
2. **The file**: `ls -l /run/<timer>/`. If it was written within the last
   period, the timer works and the exporter cannot read the file: `journalctl
   -u prometheus-node-exporter` says why, and `NODE_EXPORTER_ARGS` in
   `/etc/conf.d/prometheus-node-exporter` names each file's directory.

### 7.7 A dataset gets no new snapshot

**`HostSnapshotStale`**, `routine`, one alert per dataset, today `nas/immich`
alone, immich's library: the newest snapshot that `sanoid` took of it is over
36 hours old, or it has none. What is deleted or spoiled from then on has no
copy on the host. The originals still have a copy off site, at 12 to 48 hours'
wait. The snapshots that are there stay good, and are pruned no further than
to the number the policy keeps.

**No other alert reports it.** `sanoid` exits 0 where `zfs snapshot` failed,
so its service never reads `failed`, and `HostUnitFailed` stays silent. All
that says so is a line `CRITICAL ERROR: … snapshot … failed` in its journal,
with the reason ahead of it, from `zfs`. It exits 0 as well where it fails to
prune, which no alert reports and which costs space alone.

1. **What there is**: `zfs list -t snapshot -o name,creation,used -s creation
   nas/immich`. A daily one from the last 24 hours means that `sanoid` works,
   and that the file with the age stands still: §7.6, whose alert is then there
   too.
2. **Does the timer run?** `systemctl list-timers sanoid.timer` names its last
   run and its next. One that is not listed is not started: `sudo systemctl
   enable --now sanoid.timer`.
3. **What did the last run say?** `journalctl -u sanoid.service --since -2d`.
   `taking snapshot nas/immich@autosnap_…` with no error after it is a snapshot
   that was made. After a `CRITICAL ERROR`:
   -   `out of space` is a full pool: `zfs list -o name,used,avail,refer
       nas nas/build nas/scratch nas/immich`. Free what is the largest and can
       go, or `sudo zfs destroy nas/immich@<snapshot>` for the oldest ones,
       whose `used` in step 1 says what each alone gives back. A pool this
       full fails immich's uploads as well.
   -   `dataset does not exist` is a dataset that is not there: the pool is not
       imported (§7.3), or the dataset was renamed or destroyed.
   -   A complaint about its configuration is `/etc/sanoid/sanoid.conf`, held
       against §4.
4. **Is the dataset mounted?** `findmnt /mnt/nas/Immich` reads `nas/immich`. A
   dataset that is not mounted gets its snapshots all the same, but immich is
   then without its library (§5): `sudo zfs mount nas/immich`, and
   `sudo exportfs -ra`.
5. **Take one by hand meanwhile**, if the cause takes longer to mend:

       sudo zfs snapshot nas/immich@by-hand-$(date -u +%F)

   It ends no alert, which counts the ones `sanoid` takes, and it stays until
   it is removed: `sudo zfs destroy nas/immich@by-hand-<date>`.
6. **Done when** `sudo systemctl start sanoid.service` has made step 1 print a
   new daily one. The alert resolves within 15 minutes of it.

## 8. ssh from the internet

The host is reached by ssh from the internet as `homelab.h.ucw.phd`, port
59902, with no overlay to open first. The row `homelab` of
`conventions.hosts` declares the site gateway's openings in both
families and the `kluster-ddns` target that keeps both `A` and `AAAA` at
the name ([gateway.md](gateway.md) §4.2 rule 10). What answers is on the
host, and is the host's own
configuration, the aconfmgr role `sshd-internet`:

| Piece | What it is |
| --- | --- |
| `sshd-internet.service` | the distribution's `sshd.service`, on a configuration of its own |
| `/etc/ssh/sshd_internet_config` | that configuration, whole: port 59902, the account `aetf` alone, public keys alone |
| `/etc/ssh/internet_keys/aetf` | the keys it admits, owned by root |

**It is a daemon of its own, and not a second port of the main one.** The
main sshd, on 59901, admits accounts and keys that have no business on the
internet: `virt`, whose key CI holds and whose reach of libvirt is root in
effect (§6), an account whose keys a webhook adds, and whatever
`~/.ssh/authorized_keys` names, which any program of `aetf` can write. With
a daemon apart, a way in that is added to the main one stays at home unless
somebody adds it here as well. A flood from the internet fills this
daemon's own limit of unauthenticated connections, and not the one that the
home and the `physical` runs log in under.

**A key here opens everything the account has**, sudo's shared
authentication and `.credentials/` among it
([threat-model.md](../threat-model.md) §4). sshd itself turns a source that
keeps failing away for a while (`PerSourcePenalties`), and the gateway
leaves the client's address as it was, so it counts by the real source.
Each login is in `journalctl -u sshd-internet`, with its source and the
fingerprint of its key.

**To close it**: `sudo systemctl stop sshd-internet`. Sessions that
are open stay, and so does every other login. `systemctl disable` keeps it
closed across a boot.

**When a device that holds an admitted key is lost**, in this order. The key
may open more than this host: today the operator's phone and the XPS hold
the same one, and it also opens the state backend's box, the site gateway,
the XPS, the VPS and the operator's GitHub account. So first stop the entry, then
give the devices that are left a way in, and only then take the old key
away.

1.  **Close the entry, and the overlay to the device**:
    `sudo systemctl stop sshd-internet`. If the device is a member of the
    overlay, take away its authorization at ZeroTier Central, and then its
    entry out of `conventions.overlay.ROSTER`, which declares it authorized
    ([gateway.md](gateway.md) §2.1). A member reaches the home as a device
    on the server LAN does.
2.  **Give each device that is left a new key**, one each. Add it wherever
    that device logs in, and log in with it before going on.
3.  **Take out the old key, and any other the lost device held**, by its
    fingerprint, which `ssh-keygen -lf <file>` prints for each line:
    -   the aconfmgr role, and `/etc/ssh/internet_keys/aetf`;
    -   `~/.ssh/authorized_keys` and `~/.ssh/authorized_keys.local`, by
        which the main sshd admits it at home and over the overlay;
    -   the same files on every other machine the account logs in to, the
        XPS, the VPS and the site gateway among them. On the gateway the
        list is `/root/.ssh/authorized_keys`, and what this repository
        declares of it is [gateway.md](gateway.md) §1.4;
    -   the GitHub account's SSH keys;
    -   `operator-keys.txt` of the state backend, whose box takes the new
        list by its replacement ([state-backend.md](state-backend.md) §7.5).
4.  **End every session but your own.** This prints where each came from:

        loginctl list-sessions --no-legend | while read -r id _; do echo "$id $(loginctl show-session "$id" -p RemoteHost -p Timestamp -p Leader --value | tr '\n' ' ')"; done

    One with an address is a login by ssh, and `sudo loginctl
    terminate-session <id>` ends it. An address at home or on the overlay
    proves nothing, since the device may be there.
5.  **Read whether the lost device used the key since the loss**, by its
    fingerprint:

        log=$(journalctl --no-pager -u sshd-internet -u sshd --since '<the day of the loss>') && { wc -l <<<"$log"; grep -F '<fingerprint>' <<<"$log"; }

    The first line counts what the journal held, and without it there is no
    reading. Each line after it is a login with the key, with its time and
    its source. While another device held the same key, its own logins are
    among them: one that you cannot place as that device's is the lost
    one's. The other machines of step 3 have logs of their own, and a login
    there counts as well.
6.  **Sign the device out of DSH**, the server of agent sessions that
    `aetf` runs on this host and the phone drives. Put a new token in
    `~/.config/claude-code-keys/dsh-web.env`, and then sign the device out
    in DSH's own list of devices: a client that is signed in keeps its
    session for up to thirty days, whatever the token. The phone's app,
    DSH Go, signs in as a browser does, so it is in that list.
7.  **If the lost device used the key, or could have been used unlocked, the
    host is taken as somebody else's**: a session of `aetf` can leave a key,
    a user unit or, through sudo, anything at all. The host is set up again
    from its configuration. What the account held there is retired with it:
    the host's own SSH key is taken out wherever step 3 names and a new one
    is drawn, its `gh` login is revoked, and DSH's token is drawn again on
    the new host. The kit's rotation ([credentials.md](../credentials.md)
    §2.1) follows, and not before, since what is minted on a host that is
    still held is read again.
8.  **Open the entry again**: `sudo systemctl start sshd-internet`.

**When the phone cannot log in from away**, it is one of these:

-   **Nothing answers at either address**: the uplink, the gateway or the
    host is down. The overlay to the gateway is the way to tell which.
-   **The name leads to an address that does not answer**: its `A` or
    `AAAA` record is off the gateway's live address, which `gateway-health`
    reports (gateway.md §3, "A public name of the home off the WAN
    address"). `kluster-ddns` on the gateway keeps both `A` and `AAAA`
    current automatically after a lease or prefix change.
-   **It answers over IPv4 and not over IPv6**: check `kluster-ddns` on
    the gateway (`journalctl -u kluster-ddns -n 50 --no-pager`) and the
    gateway's PD lease and bridge addresses (gateway.md §3, "A public
    name of the home off the WAN address" and "The PD lease no longer
    reads as declared").
-   **The connection is refused**: `systemctl status sshd-internet`.
-   **It is dropped or hangs, and works again after some minutes**: either
    sshd is turning the source away for its failed logins, for up to ten
    minutes, or over IPv6 the gateway's intrusion prevention has dropped
    the pair of addresses for five (gateway.md §4.4). The first is in
    `journalctl -u sshd-internet`, as a connection that was refused under a
    penalty. A mobile carrier can put strangers behind the phone's IPv4
    address, so the failures need not be the phone's. The second is in the
    console's list of threats.
-   **The key is refused**: `journalctl -u sshd-internet` names the account
    and the source, and `ssh-keygen -lf /etc/ssh/internet_keys/aetf` the keys
    that are admitted.
