#!/bin/sh
# Start syncthing, which drops its index IDs at its first start on a home that
# came back from a copy, and passes no flag at a start whose record names the
# witness. This is the command of the instance's container
# (`kluster.components.apps.syncthing`, which says why and what the record
# misses). It is shell because the image carries no other interpreter.
#
# $1 is the instance's home, $2 the URL of its health check, and the rest the
# command that starts syncthing, whose last arguments are syncthing's own.
#
# The home holds two files of this script's. The witness is an empty file,
# made at a start that drops the IDs and not touched after it. The record
# holds the witness's inode number and the time the kernel last changed that
# inode, which no copy of the witness has. A start whose record names the
# witness becomes syncthing, with the arguments it was given. Every other
# start passes the flag that drops the IDs as well, and writes the record
# once the drop is on disk. So whatever is missing, cut short or unreadable
# drops, and so does the start after one that ended before its record.
#
# No `set -e`: a step on the witness or the record that fails must not keep
# syncthing from starting. It leaves no record, so the next start drops again.
set -u

home=$1
health=$2
shift 2

# syncthing's name for the directory of its index. A release that moves it
# fails the flush below, and so leaves no record.
index=$home/index-v2
witness=$home/index-ids.witness
record=$home/index-ids.dropped

child=
stopping=
status=
# The kubelet signals this process alone. A signal that comes before `child`
# is set is passed on by the loop in `start`.
trap 'stopping=1; [ -z "$child" ] || kill -TERM "$child" 2>/dev/null' TERM

# What the record holds: nothing where the witness cannot be read.
identity() {
    stat -c '%i %z' "$witness" 2>/dev/null
}

# Whether syncthing's API answers. The body decides, not the status: while it
# opens its index, ahead of the drop, syncthing serves its log with status 200
# at every path (`migratingAPI` in its cmd/syncthing/main.go).
healthy() {
    [ "$(curl -s -m 2 "$health" | tr -d ' \n')" = '{"status":"OK"}' ]
}

running() {
    kill -0 "$child" 2>/dev/null
}

# Start "$@" as the child, and return once its API answers, or fail once it
# has ended.
start() {
    [ -z "$stopping" ] || exit 0
    "$@" &
    child=$!
    while running; do
        [ -z "$stopping" ] || kill -TERM "$child" 2>/dev/null
        if healthy; then return 0; fi
        sleep 1
    done
    return 1
}

# Wait until the child has ended, and leave its exit status in `status`. A
# signal ends a `wait` early, with a status of its own.
ended() {
    while running; do
        wait "$child"
    done
    wait "$child"
    status=$?
    child=
}

# Write the record, once the witness and the index are on disk: a commit of
# the index outlives syncthing and not a power cut. Each file is flushed by
# name because the image's `sync -f` does not report a write that failed.
write_record() {
    named=$(identity)
    if [ -n "$named" ] && sync "$witness" "$index" "$index"/* \
        && echo "$named" >"$record.new" && mv "$record.new" "$record"; then
        echo "the index IDs are dropped, and $record names $witness: the next start keeps them"
    else
        echo "the index IDs are dropped, and $record could not be written: the next start drops them again" >&2
    fi
}

# Run "$@" with the drop until it ends, and fail where it ended before its
# API answered. syncthing drops the IDs before it sets its API up.
drop() {
    if start "$@" --debug-reset-delta-idxs; then
        write_record
        ended
    else
        ended
        return 1
    fi
}

named=$(identity)
if [ -n "$named" ] && [ "$(cat "$record" 2>/dev/null)" = "$named" ]; then
    echo "$record names $witness: this start keeps the index IDs"
    [ -z "$stopping" ] || exit 0
    exec "$@"
fi

echo "$record does not name $witness as it is on this volume: this start drops the index IDs"
rm -rf "$record" "$witness"
touch "$witness"

# Status 1 is syncthing's own for a start that failed. A start that drops the
# IDs fails so where the index lists a folder with no database, which a start
# without the drop repairs, unless the folder is paused. Any other status, a
# kill's among them, ends the container, since a killed syncthing can leave a
# process that still answers.
if ! drop "$@" && [ "$status" -eq 1 ] && [ -z "$stopping" ]; then
    echo "syncthing ended before its API answered: starting it once without the drop, which repairs an index that lists a folder with no database, unless the folder is paused"
    if start "$@"; then
        kill -TERM "$child"
        ended
        [ "$status" -ne 0 ] || [ -n "$stopping" ] || drop "$@"
    else
        ended
    fi
fi
exit "$status"
