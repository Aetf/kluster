#!/bin/sh
# The record of a successful backup of a store whose backup refuses to
# shrink: the last of its backup pod's containers, in rclone's image
# (`components.monitoring.stores`), which runs only once `vmbackup` has
# succeeded. It records at `RECORD` in `BUCKET` the rows `backup-check.sh`
# read before the backup, the store's and each past month's, which the
# snapshot the backup copied holds at least, but for what the store has
# deleted for its age since. rclone compares the object's checksum with what
# it sent once it has written it, and fails where the two differ.
set -eu

rclone copyto "$WORK/rows" "$BUCKET/$RECORD"
echo "recorded $(head -n 1 "$WORK/rows") rows at $RECORD"
