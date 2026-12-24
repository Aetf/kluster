#!/bin/sh
# Whether a store whose backup refuses to shrink may be backed up: the first
# of its backup pod's containers, in rclone's image
# (`components.monitoring.stores`), ahead of `vmbackup`.
#
# The rows the store at `STORE` holds are read before the backup and compared
# with what the last successful backup recorded at `RECORD` in `BUCKET`,
# beside the backup, and a store holding fewer is not backed up. The store
# deletes a sample for its age alone, `RETENTION` seconds, so fewer rows that
# are not old enough is a store that started without its history, or with
# part of it, which a backup would then overwrite.
#
# So the comparison leaves out the months the retention has begun to delete,
# the ones that began longer ago than it: their rows are taken off the count
# read now and off the count recorded. The store keeps each month's samples
# in parts of that month alone, under `data/{small,big}/<YYYY_MM>`, and
# deletes a part once its newest sample is too old, and a month once its last
# moment is, so no other month ever loses a row to its age.
#
# The two counts are sums, so a loss of the months still kept is seen where
# it is larger than what the store has taken in since the last backup, and a
# loss inside a month being deleted is not seen. The months are not compared
# one by one, though the record holds each: a series deleted by hand leaves a
# kept month with fewer rows once that month's parts are next merged, however
# much later, and a whole store would be refused then.
#
# `/metrics` gives the store's rows as one sum, in memory and on disk. A
# month's are the sum over the parts its `parts.json` lists, each part's in
# its `metadata.json`, read from the claim at `DATA`. The running month is
# left out of the months, since its parts merge all the time and it is never
# one being deleted. The months are read ahead of the sum: a part deleted
# between the two then reads as rows missing, which refuses this run and not
# the next. The other way around it would be recorded as rows of months still
# kept, which every later run would lack. The store answers `/metrics` out of
# an answer up to a second old (`lib/appmetrics/appmetrics.go` at v1.150.0),
# so the sum is read two seconds after the months.
#
# Data that does not read fails the run, since a month read as empty would let
# a loss pass, and be recorded so.
#
# `WORK/rows` is what `backup-record.sh` records once the backup has
# succeeded: the store's rows on its first line, then each month and its rows.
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
# A pod made before this script read `DATA` and `RETENTION` sets neither and
# mounts no data: it reads no month, and compares the two sums whole.
DATA=${DATA:-/victoria-metrics-data}

now=$(date +%s)
running=$(date -u -d "@$now" +%Y_%m)
oldest=${RETENTION:+$(date -u -d "@$((now - RETENTION))" +%Y_%m)}

# The rows on disk of the month $1, none where it is gone. A month half
# deleted has no `parts.json` left, and a part listed and then merged away, or
# deleted, no `metadata.json`: each fails the read.
rows_of() {
	total=0
	[ -d "$DATA/data/small/$1" ] || {
		echo 0
		return
	}
	listed=$(cat "$DATA/data/small/$1/parts.json") || return 1
	for part in $(echo "$listed" | grep -oE '[0-9A-F]{16}'); do
		file=$DATA/data/small/$1/$part/metadata.json
		[ -e "$file" ] || file=$DATA/data/big/$1/$part/metadata.json
		held=$(sed -n 's/.*"RowsCount":\([0-9][0-9]*\).*/\1/p' "$file") || return 1
		[ -n "$held" ] || return 1
		total=$((total + held))
	done
	echo "$total"
}

# The rows the file $1 gives the months the retention has begun to delete.
leaving() {
	awk -v oldest="$oldest" 'NR > 1 && ($1 "") <= (oldest "") { n += $2 } END { printf "%.0f", n }' "$1"
}

echo "reading how many rows $STORE holds of each month"
if [ -n "${RETENTION:-}" ] && ! ls "$DATA/data/small" >/dev/null; then
	echo "the store's data in $DATA could not be read" >&2
	exit 1
fi
: >"$WORK/months"
for directory in "$DATA"/data/small/[0-9][0-9][0-9][0-9]_[0-9][0-9]; do
	month=${directory##*/}
	if [ ! -d "$directory" ] || [ "$month" = "$running" ]; then
		continue
	fi
	tries=5
	until held=$(rows_of "$month"); do
		tries=$((tries - 1))
		if [ "$tries" -eq 0 ]; then
			echo "the parts of $month in $DATA could not be read" >&2
			exit 1
		fi
		sleep 1
	done
	echo "$month $held" >>"$WORK/months"
done

echo "reading how many rows $STORE holds"
sleep 2
wget -q -T 60 -O "$WORK/metrics" "$STORE/metrics"
rows=$(awk '/^vm_rows\{type="storage\// { n += $2 } END { printf "%.0f", n }' "$WORK/metrics")
{
	echo "$rows"
	cat "$WORK/months"
} >"$WORK/rows"

echo "reading the rows the last backup recorded at $RECORD"
read=0
rclone cat --error-on-no-transfer "$BUCKET/$RECORD" >"$WORK/recorded" || read=$?
case $read in
0)
	recorded=$(head -n 1 "$WORK/recorded")
	case $recorded in
	'' | *[!0-9]*)
		echo "$RECORD holds no number of rows" >&2
		exit 1
		;;
	esac
	kept=$((rows - $(leaving "$WORK/rows")))
	expected=$((recorded - $(leaving "$WORK/recorded")))
	if [ "$kept" -lt "$expected" ]; then
		echo "$STORE holds $kept rows of the months after $oldest, fewer than the $expected the last backup recorded at $RECORD: it started without all of its history, and it is not backed up" >&2
		exit 1
	fi
	;;
9) echo "no backup has recorded its rows at $RECORD" ;;
*)
	echo "the backup bucket did not return $RECORD" >&2
	exit 1
	;;
esac
echo "$STORE holds $rows rows; backing it up"
