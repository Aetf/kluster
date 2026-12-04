#!/bin/sh
# Whether a store that keeps every row may be backed up: the first of its
# backup pod's containers, in rclone's image (`components.monitoring.stores`),
# ahead of `vmbackup`.
#
# The store's backup refuses to shrink. The number of rows the store at
# `STORE` holds is read before the backup and compared with the number the
# last successful backup recorded at `RECORD` in `BUCKET`, beside the backup,
# and a store holding fewer is not backed up. A store whose retention keeps
# every row never holds fewer, so fewer is a store that started without its
# history, which a backup would then overwrite. The number read is left in
# `WORK/rows` for `backup-record.sh`, which records it once the backup has
# succeeded.
#
# The store's exposition is read by the image's busybox `wget`, once, as the
# snapshot that follows is taken from the same store once: a store that does
# not answer fails the run, and the next hour's tries again. The record is
# read with one `rclone cat` under `--error-on-no-transfer`, which tells the
# answers apart: exit 0 is the record read, an empty one included, and exit 9
# is no record, where rclone would otherwise read a name the bucket does not
# hold as nothing read, with exit 0 (`kluster.lib.bucket`). No record is a
# store never backed up, which is backed up; any other exit, a bucket or a
# key that did not answer, fails the run.
set -eu

echo "reading how many rows $STORE holds"
wget -q -T 60 -O "$WORK/metrics" "$STORE/metrics"
rows=$(awk '/^vm_rows\{type="storage\// { n += $2 } END { printf "%.0f", n }' "$WORK/metrics")

echo "reading the rows the last backup recorded at $RECORD"
read=0
rclone cat --error-on-no-transfer "$BUCKET/$RECORD" >"$WORK/recorded" || read=$?
case $read in
0)
	recorded=$(cat "$WORK/recorded")
	case $recorded in
	'' | *[!0-9]*)
		echo "$RECORD holds no number of rows" >&2
		exit 1
		;;
	esac
	if [ "$rows" -lt "$recorded" ]; then
		echo "$STORE holds $rows rows, fewer than the $recorded the last backup recorded at $RECORD: it started without its history, and it is not backed up" >&2
		exit 1
	fi
	;;
9) echo "no backup has recorded its rows at $RECORD" ;;
*)
	echo "the backup bucket did not return $RECORD" >&2
	exit 1
	;;
esac
printf '%s' "$rows" >"$WORK/rows"
echo "$STORE holds $rows rows; backing it up"
