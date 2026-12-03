#!/bin/sh
# The etcd restore-verify's fetch: the newest etcd snapshot in the backup
# bucket, downloaded into the run's working directory for the restore-verify
# that follows it (`components.backup.etcd`). It runs in rclone's image,
# whose busybox runs it, with the remote `kluster.lib.bucket` configures and
# the snapshots' read-only key in its environment.
#
# 1. `list` the names under `PREFIX/` in `BUCKET`, read off the bucket rather
#    than off the snapshot job's status. The prefix is addressed with its
#    trailing `/`, so rclone sends no HEAD for it, which B2 would refuse a
#    key without `listBuckets`.
# 2. `stale`: the newest of them stamped no earlier than `MAX_AGE` seconds
#    ago. The stamp is fixed-width, so name order is time order and the
#    window's names are those at or after the name of its start; none is
#    `stale`.
# 3. `name`: a newest of another form than talos-backup's.
# 4. `download` it to `WORK/snapshot.age`. `--error-on-no-transfer` makes a
#    read of nothing a failure, where rclone would otherwise exit 0 on a name
#    the bucket no longer holds.
#
# It ends by writing the object's name to `WORK/name`, which the
# restore-verify reads. Every failure ends the run with a line
# `FAILED <step>: …` naming what it looked for.
set -eu

fail() {
	echo "FAILED $1: $2" >&2
	exit 1
}

now=$(date -u +%s)
since=$(date -u -d "@$((now - MAX_AGE))" +%Y-%m-%dT%H:%M:%SZ)
first="$CLUSTER-$since"

echo "listing $PREFIX/ from $PREFIX/$first, the snapshots of the last $MAX_AGE seconds"
rclone lsf --files-only "$BUCKET/$PREFIX/" >"$WORK/listing" || fail list "the backup bucket did not list $PREFIX/"
newest=$(sort "$WORK/listing" | awk -v first="$first" '$0 >= first' | tail -n 1)
rm -f "$WORK/listing"
[ -n "$newest" ] || fail stale "no snapshot under $PREFIX/ is named for $since or later, which covers none at all"
name=$PREFIX/$newest
case $name in
"$PREFIX/$CLUSTER-"[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z.snap.age) ;;
*) fail name "$name is not named $PREFIX/$CLUSTER-<RFC 3339 UTC>.snap.age" ;;
esac

echo "downloading $name"
rclone copyto --error-on-no-transfer "$BUCKET/$name" "$WORK/snapshot.age" || fail download "$name did not download"
printf '%s\n' "$name" >"$WORK/name"
