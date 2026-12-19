#!/bin/sh
# This node's thin pool, built by the container beside the driver that
# `components.topolvm` declares, in TopoLVM's image, whose dash runs it: the
# thin pool `THIN_POOL` of the volume group `VOLUME_GROUP` on `PARTITION`,
# made where the partition is blank and adopted where it carries the group
# (cluster/storage.md §3.4).
#
# A pass reads the partition and ends in one verdict, which is logged when it
# is another than the last:
#
#   built     the group is on the partition and holds the pool
#   waiting   the partition is not made, or another pass runs on this node
#   refused   the partition carries anything else, named
#   failed    a command failed, named; what it printed is logged beside it
#
# A pass takes the device the partition is once, and reads, judges and writes
# that one. It writes to the disk in two steps alone, the group and then the
# pool, and each only on what reading has shown:
#
# - The group is looked for first, as the physical volume on this very
#   partition, and is never made where it is found.
# - Otherwise the partition has to be blank: its first and its last 1 MiB
#   read, and hold nothing but zeros. A partition is so where Talos has just
#   made it, or where a person has wiped it, and is taken as given up, whatever
#   lies between. Anything else at either end is refused, whether or not a tool
#   knows what it is.
# - No command that writes is told to answer its own questions, and none has
#   anybody to ask. vgcreate looks at the partition itself, and refuses one in
#   use or one with a signature it finds. It finds few between two zeroed ends:
#   that is a second look, and no guard for what lies there.
# - A command that fails ends the pass, and is never read as an answer.
#
# Two passes are kept apart by `LOCK`, a file on the node that every pod here
# shares, for as long as the shell of one lives, or the subshell its pass runs
# in: a pod that replaces another finds it held until the other's shells are
# gone. An LVM command can outlive them, killed and not yet let go by the
# kernel, and does not hold it, since LVM closes what it inherits. LVM's own
# locks on the node keep that one apart: the next pass's listing waits for the
# command that holds them, and a second group or pool of the name is refused.
#
# The first pass ends by making `FIRST_PASS`, whatever its verdict, for the
# probe that lets the driver start. A verdict other than `built` is followed
# by another pass every `RETRY_SECONDS`.
set -u

MIB=1048576

# The node's LVM, in the node's namespaces, the way the driver runs it. The
# file descriptor it would warn about is the lock's.
lvm() {
	LVM_SUPPRESS_FD_WARNINGS=1 nsenter -m -u -i -n -p -t 1 /sbin/lvm "$@" </dev/null
}

# `zeros <begins|ends> <offset>`: cmp exits 1 for a byte that is no zero and
# for a partition that ends too soon, and above 1 for a read that failed.
zeros() {
	cmp --bytes="$MIB" --ignore-initial="$2:0" "$device" /dev/zero >/dev/null
	case $? in
	0) ;;
	1) echo "refused: not 1 MiB of zeros where $PARTITION $1" && return 1 ;;
	*) echo "failed: reading 1 MiB where $PARTITION $1" && return 1 ;;
	esac
}

blank() {
	size=$(blockdev --getsize64 "$device") || {
		echo "failed: the size of $PARTITION"
		return 1
	}
	zeros begins 0 && zeros ends $((size - MIB))
}

# The thin pool fills the group but for its metadata: the metadata, the spare
# LVM keeps of it, and as much again left free for it to grow into. A 64 KiB
# chunk is given 128 bytes of metadata, 1/512 of the pool, so a 515th part of
# the group holds that for a pool of the other 512.
make_pool() {
	extents=$(lvm vgs --noheadings --options vg_extent_count "$VOLUME_GROUP") || return 1
	metadata=$(((extents + 514) / 515))
	echo "making the thin pool $THIN_POOL in the volume group $VOLUME_GROUP" >&2
	lvm lvcreate --type thin-pool --name "$THIN_POOL" \
		--extents $((extents - 3 * metadata)) --poolmetadatasize $((metadata * 4))m \
		--chunksize 64k --zero y --discards passdown "$VOLUME_GROUP" >&2
}

judge() {
	if [ ! -e "$PARTITION" ]; then
		echo "waiting: $PARTITION is not made"
		return
	fi
	device=$(readlink -f "$PARTITION")
	number=$(stat --format '%t %T' "$device") || {
		echo "failed: $PARTITION has no device number"
		return
	}
	on_partition="pv_major=$((0x${number% *})) && pv_minor=$((0x${number#* }))"
	carried=$(lvm pvs --noheadings --options pv_fmt,vg_name --select "$on_partition") || {
		echo "failed: listing the physical volumes"
		return
	}
	# The format and the group: both, the format alone for a physical volume
	# of no group, or neither for a partition that is no physical volume.
	# shellcheck disable=SC2086
	set -- $carried
	case $#:${2-} in
	"2:$VOLUME_GROUP") ;;
	0:)
		blank || return 0
		echo "making the volume group $VOLUME_GROUP on $PARTITION" >&2
		lvm vgcreate --physicalextentsize 4m "$VOLUME_GROUP" "$device" >&2 || {
			echo "failed: making the volume group $VOLUME_GROUP on $PARTITION"
			return
		}
		;;
	*)
		echo "refused: a physical volume of ${2:-no} volume group on $PARTITION"
		return
		;;
	esac
	pool=$(lvm lvs --noheadings --options segtype --select "lv_name=$THIN_POOL" "$VOLUME_GROUP") || {
		echo "failed: listing the volume group $VOLUME_GROUP"
		return
	}
	# shellcheck disable=SC2086
	set -- $pool
	if [ "${1-}" != thin-pool ]; then
		make_pool || {
			echo "failed: making the thin pool $THIN_POOL in the volume group $VOLUME_GROUP"
			return
		}
	fi
	echo "built: the thin pool $THIN_POOL of the volume group $VOLUME_GROUP on $PARTITION"
}

pass() {
	if flock --nonblock 9; then
		judge
	else
		echo "waiting: another pass on this node holds $LOCK"
	fi
}

# A termination waits for the pass in hand, so it cuts no command short, and
# ends a wait at once.
trap 'exit 0' TERM

said=
while :; do
	verdict=$(pass 9>"$LOCK") || verdict="failed: the pass ended on the shell error logged here"
	[ "$verdict" = "$said" ] || echo "$verdict"
	said=$verdict
	: >"$FIRST_PASS"
	case $verdict in built:*) break ;; esac
	sleep "$RETRY_SECONDS" &
	wait $!
done
sleep infinity &
wait $!
