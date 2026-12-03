#!/bin/sh
# The state backend's dump-age check: the age of the newest dump under the
# dump prefix of the appliance's bucket, read off its name
# (`components.monitoring.state_backend`). It runs in rclone's image, whose
# busybox runs it, with the remote `kluster.lib.bucket` configures and the
# freshness key in its environment, which may list the prefix and read
# nothing in it.
#
# It lists every name under `PREFIX` in `BUCKET`, the prefix addressed with
# its trailing `/`, so rclone sends no HEAD for it, which B2 would refuse a
# key that may only list. Every verdict it then reaches is a line of its own,
# `dumps: FAILED — <what was measured>; playbook: <document> §<section>`, or
# `dumps: ok — <what was measured>` for a pass (physical/state-backend.md §6):
#
# - each name not of a dump's form, `<stamp>.dump.age` with the stamp
#   `YYYYMMDDTHHMMSSZ` in UTC, since nothing but the appliance uploads there;
# - no dump under the prefix;
# - the newest dump stamped more than `MAX_AGE` seconds ago. The stamp is
#   fixed-width, so name order is time order, and the age is read off the
#   stamp of the last name;
# - a key B2 refuses: a listing B2 answers with 401 or 403, the statuses its
#   S3-compatible API refuses credentials and a call they may not make with,
#   whose line rclone prints with the status (`StatusCode: 403,`) and the S3
#   code (`AccessDenied`, `InvalidAccessKeyId`, `SignatureDoesNotMatch` and
#   the like). The verdict sends the reader to the mint;
# - any other failure of the listing: B2 did not answer, and nothing is
#   known about the dumps this run.
#
# It exits 0 when every verdict passed and 1 otherwise. A refusal names the
# key's Secret, `KEY_SECRET`, and never the key's id or the key. The listing
# and rclone's errors are written to `WORK`, and rclone's errors are printed
# as they were.
set -u

REBUILD_PLAYBOOK='docs/physical/state-backend.md §7.3'
MONITORING_PLAYBOOK='docs/physical/state-backend.md §6'
KEY_PLAYBOOK='docs/credentials.md §4'
MINT='credentials derived b2-freshness-dumps mint'

failed=0
fail() {
	printf 'dumps: FAILED — %s; playbook: %s\n' "$1" "$2"
	failed=1
}

# A span of seconds in hours, to a tenth, rounded half up.
hours() {
	sign= span=$1
	if [ "$span" -lt 0 ]; then
		sign=- span=$((-span))
	fi
	tenths=$(((span * 10 + 1800) / 3600))
	echo "$sign$((tenths / 10)).$((tenths % 10)) h"
}

echo "checking the age of the newest dump under $PREFIX, listing it as the key in the Secret $KEY_SECRET"
rclone lsf --recursive --files-only "$BUCKET/$PREFIX" >"$WORK/listing" 2>"$WORK/errors"
status=$?
cat "$WORK/errors" >&2
if [ "$status" -ne 0 ]; then
	if grep -qE 'StatusCode: 40[13],' "$WORK/errors"; then
		fail "B2 refused the key in the Secret $KEY_SECRET, so $PREFIX was not listed — \`$MINT\` mints the key again and seals it" "$KEY_PLAYBOOK"
	else
		fail "B2 did not answer the listing (rclone exited $status), so nothing is known about the dumps this run" "$MONITORING_PLAYBOOK"
	fi
	exit 1
fi

newest=
sort -o "$WORK/listing" "$WORK/listing"
while IFS= read -r name; do
	case $name in
	[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.dump.age) newest=$name ;;
	*) fail "'$PREFIX$name' under $PREFIX is not named like a dump — nothing but the appliance uploads there, so something else has" "$REBUILD_PLAYBOOK" ;;
	esac
done <"$WORK/listing"

if [ -z "$newest" ]; then
	fail "no dump under $PREFIX — no dump holding state has landed within the retention window: the box refuses to upload one that holds no stack (a box replaced and not restored, or a site before its first \`pulumi stack init\`), or its dump timer never fired" "$REBUILD_PLAYBOOK"
	exit 1
fi

taken=$(date -u -D '%Y%m%dT%H%M%SZ' -d "${newest%.dump.age}" +%s)
age=$(($(date -u +%s) - taken))
if [ "$age" -gt "$MAX_AGE" ]; then
	fail "the newest dump, $PREFIX$newest, was taken $(hours "$age") ago, and $(hours "$MAX_AGE") is the most a backup on this timer may be behind — the timer has stopped landing objects: its runs fail, the refusal of an archive holding no stack (a box replaced and not restored) among the causes, or it no longer runs" "$REBUILD_PLAYBOOK"
fi
if [ "$failed" -eq 0 ]; then
	echo "dumps: ok — the newest dump, $PREFIX$newest, was taken $(hours "$age") ago (allowed: $(hours "$MAX_AGE"))"
fi
exit "$failed"
