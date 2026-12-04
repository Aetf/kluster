#!/bin/sh
# The record of a successful backup of a store that keeps every row: the last
# of its backup pod's containers, in rclone's image
# (`components.monitoring.stores`), which runs only once `vmbackup` has
# succeeded. It records at `RECORD` in `BUCKET` the number of rows
# `backup-check.sh` read before the backup, which the snapshot the backup
# copied holds at least. rclone compares the object's checksum with what it
# sent once it has written it, and fails where the two differ.
set -eu

rclone copyto "$WORK/rows" "$BUCKET/$RECORD"
echo "recorded $(cat "$WORK/rows") rows at $RECORD"
