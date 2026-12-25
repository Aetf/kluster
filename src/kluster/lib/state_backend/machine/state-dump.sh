#!/usr/bin/bash
# Dump the Pulumi state, verify it, encrypt it to the age recipients, upload to B2.
#
# Runs on the appliance from a systemd timer (physical/state-backend.md §5).
# Shell rather than Python because the box has no interpreter: Fedora CoreOS
# ships none, and nothing is installed here beyond the age binary
# `age-install.service` fetches and the rclone image `rclone-pull.service`
# pulls. Everything else this uses -- bash, coreutils, gawk, podman -- is in
# the image (state-backend.md §1 names the rule, and the test that holds the
# template to it).
#
# **Every object under the dump prefix holds at least one stack checkpoint,
# and this is the uploader that refuses anything else** (state-backend.md
# §5). The operator's `state.verify_dump` holds its archives to the same
# rule. A backend serving no stack -- a box replaced and not yet restored,
# or a site before its first `pulumi stack init` -- dumps to a plausible
# archive whose restore brings nothing back, and uploaded, it would become
# the newest object: the one every recovery takes. So the run reads the
# archive it is about to encrypt, counts the stack checkpoints in its rows,
# and fails without uploading when there are none; the newest object stays
# the last dump that held state. Reading an archive rather than a stream is
# why the dump lands in the clear beside its own ciphertext for the steps
# that read it instead of being piped straight into `age`.
#
# The upload is rclone's, over B2's S3-compatible API, run in its pinned
# image. The key holds `writeFiles` alone -- it cannot list, read, or delete
# -- which is why the copy sends no HEAD of the object before or after it, at
# any size (`--no-check-dest`, `--s3-no-head`, `--multi-thread-streams 1`):
# B2 refuses a HEAD to that key. And it is why pruning is a bucket lifecycle
# rule rather than this script's job.
# rclone tries a request that fails on the network or on a 429, 500 or 503
# again itself, under the bound its remote's variables carry
# (`kluster.lib.bucket`), and B2's refusal of the key is final at once; a
# failure ends the run with rclone's own lines, which name what B2 answered.
#
# `state-dump count-stacks` reads what `pg_restore --data-only` prints on
# standard input and prints how many stack checkpoints its rows hold: the
# parser below, reachable on its own so the suite can hold it to the
# operator's copy of the grammar. It reads `$PG_DATABASE` as the run does.
#
# Every stage announces itself before it starts. The journal is this box's
# only trace, and a run that hangs says where it hangs only if the stage
# said so first.

set -euo pipefail

CONTAINER='pgstate'

# Where the archive and its ciphertext sit while the run needs them. Not
# /tmp: that is a tmpfs sized from a 1 GB box's memory, and this holds the
# whole state twice over for the length of one dump. The unit that runs this
# sets no `PrivateTmp=`, which would otherwise settle the same question from
# the other side: `disconnected` backs the service's /var/tmp with a tmpfs
# too, and plain `yes` hands it a private /var/tmp instead of the host's
# (butane.yaml.j2).
#
# Seams for the suite, which runs this file on a workstation where the
# recipients file and age do not exist, where the spool is a directory of the
# case's own, and where rclone is a binary of the host's, reaching a local S3
# server with the remote's variables in the run's environment. The unit sets
# none of them: it spools to the host's /var/tmp, it reads the template's
# recipients file and the age that `age-install.service` pins, and it runs
# rclone in its image.
SPOOL=${STATE_DUMP_SPOOL:-/var/tmp}
RECIPIENTS=${STATE_DUMP_RECIPIENTS:-/etc/kluster/age-recipients.txt}
AGE=${STATE_DUMP_AGE:-/opt/bin/age}
RCLONE=${STATE_DUMP_RCLONE:-rclone_in_its_image}

# The unit's environment file (butane.yaml.j2), which rclone's container is
# handed whole.
ENV_FILE='/etc/kluster/state-dump.env'

# Where the state is: the table Pulumi's Postgres backend keeps it in -- the
# backend's default name, since the connection string names no `table=`
# (`config.ClientBundle.url`) -- and the directory, under the database's
# own prefix, that holds one checkpoint key per stack. `state.STATE_TABLE`
# and `state.STACKS` are the same two, and the suite holds them equal.
STATE_TABLE='pulumi_state'
STACKS='.pulumi/stacks/'

log() { printf 'state-dump: %s\n' "$*"; }
die() { printf 'state-dump: %s\n' "$*" >&2; exit 1; }

# How many stack checkpoints the `pg_restore --data-only` output on standard
# input holds.
#
# The state table's rows are one `COPY <schema>.<table> (key, data,
# updated_at) FROM stdin;` block, a row per line with the key first and a
# tab after it, ended by a line holding `\.`; an archive with no such table
# prints no block. Every key is `<database>/<path>`, and a stack's
# checkpoint is `<database>/.pulumi/stacks/<project>/<name>.json`, or
# `.json.gz` or `.json.zst` when the backend compresses
# (`PULUMI_DIY_BACKEND_GZIP`, `PULUMI_DIY_BACKEND_ZSTD`). That is the reading
# `pulumi stack ls` makes: the meta, `.bak`, history and backup rows beside a
# checkpoint are not stacks, and a backend whose stacks were all removed
# keeps only `.bak` rows.
#
# **This is the operator's `state.checkpoints` with the keys counted instead
# of returned.** The grammar is copied line for line because nothing of this
# repository is installed on the appliance, and the alternative to a copy is
# no check here at all; `tests/test_state_dump.py` runs both over one table
# of inputs and compares the numbers, and `tests/test_state_roles.py` holds
# both to what the pinned `pulumi` writes.
count_stacks() {
  awk -v table="$STATE_TABLE" -v prefix="$PG_DATABASE/$STACKS" '
    inside && $0 == "\\." { inside = 0; next }
    inside {
      key = substr($0, 1, index($0 "\t", "\t") - 1)
      if (index(key, prefix) == 1 && substr(key, length(prefix) + 1) ~ /^.+\.json(\.gz|\.zst)?$/) count++
      next
    }
    $1 == "COPY" && $NF == "stdin;" { name = $2; sub(/^.*\./, "", name); inside = (name == table) }
    END { print count + 0 }
  '
}

# pg_dump to an archive, read it, then encrypt the archive to `$2` in `$1`.
#
# Separate steps rather than one pipeline: a stream cannot be read twice, and
# an object nobody read is one nobody discovers until a restore needs it. The
# plaintext is removed as soon as the ciphertext exists, so the peak is one
# copy of the state plus its (already compressed) encryption.
dump() {
  local spool=$1 ciphertext=$2
  local archive="$spool/state.dump" complaint="$spool/complaint"
  local -a recipients=()
  local line status stacks

  # A bare `read` strips the whitespace around a line; blank lines are
  # skipped, or age would be handed a recipient it rejects.
  while read -r line || [[ -n $line ]]; do
    if [[ -n $line ]]; then recipients+=(-r "$line"); fi
  done < "$RECIPIENTS"

  log "dumping $PG_DATABASE from $CONTAINER to $archive"
  podman exec "$CONTAINER" pg_dump -Fc -U "$PG_ROLE" "$PG_DATABASE" > "$archive" || die "pg_dump failed ($?)"

  # `pg_restore` comes from the same container as `pg_dump`; reading the
  # archive on standard input is what saves mounting the spool into it.
  # The listing is the check that `pg_restore` can read the archive at all.
  # It is not a truncation check: a custom-format archive keeps its table of
  # contents at the head, so a file cut to a few kilobytes still lists.
  log 'listing the archive'
  status=0
  podman exec -i "$CONTAINER" pg_restore --list < "$archive" > /dev/null 2> "$complaint" || status=$?
  if (( status != 0 )); then
    # With the output captured, what pg_restore said is the only account
    # of why it refused the archive, and a status on its own sends the
    # reader to a box nobody logs into to reproduce it by hand.
    die "pg_restore --list failed ($status): $(< "$complaint")"
  fi

  # The rows go straight into the parser rather than to a file: they are the
  # state in the clear, and the parser keeps nothing of them but a count.
  # This read is also the truncation check the listing is not: the database
  # has one data block, the state table's, so an archive cut anywhere past
  # its table of contents fails here -- possibly after printing every row --
  # and `pipefail` carries that status past the counter to the test below,
  # which is what refuses it whatever the count.
  log "counting the stack checkpoints in the archive's $STATE_TABLE rows"
  status=0
  stacks=$(podman exec -i "$CONTAINER" pg_restore --data-only --table="$STATE_TABLE" --file=- \
    < "$archive" 2> "$complaint" | count_stacks) || status=$?
  if (( status != 0 )); then
    die "pg_restore --data-only failed ($status): $(< "$complaint")"
  fi
  if (( stacks == 0 )); then
    die "the archive holds no stack checkpoint (no key under $PG_DATABASE/$STACKS in $STATE_TABLE), so" \
      'nothing was uploaded: every object under the dump prefix holds one (state-backend.md §5).' \
      'Either this box was replaced and its state is not restored yet -- `state-backend restore`' \
      'puts it back -- or no `pulumi stack init` has run against it yet'
  fi
  log "the archive holds $stacks stack checkpoint(s)"

  log "encrypting to $(( ${#recipients[@]} / 2 )) recipient(s)"
  "$AGE" --encrypt "${recipients[@]}" < "$archive" > "$ciphertext" || die "age failed ($?)"
  rm -f "$archive"
}

# rclone, run in its pinned image with the unit's environment, the remote's
# variables and the key's two halves among them. **No credential is ever an
# argument** (credentials.md §4): an argument is in the process table, which
# every account on the box reads through `/proc`, so `podman` reads the
# environment from its file, and the key reaches rclone as two variables of
# its container. The run's spool directory is mounted read-only at its own
# path, so that a path under it names the same file inside the container as
# outside, and labelled `Z`, the container's own, which is why it is the
# run's directory and not /var/tmp, whose label the host's other services
# read. `spool` is the run's, which `main` sets.
rclone_in_its_image() {
  podman run --rm --env-file "$ENV_FILE" --volume "$spool:$spool:ro,Z" "$RCLONE_IMAGE" "$@"
}

# Upload the file `$1` as the object `$2` of the bucket, writing and never
# reading: one `PutObject` below 200 MiB, rclone's single-part cutoff, and a
# multipart upload from there on, the object or each of its parts carrying its
# MD5 as its `Content-MD5`. rclone reads the file from the disk as it sends
# it, and holds at most four parts of 5 MiB and a 16 MiB read-ahead of it in
# memory.
#
# `--multi-thread-streams 1` is what holds that for a file of 256 MiB or more,
# rclone's multi-thread cutoff: given more streams, it sends such a file by a
# path that asks for the finished object with a HEAD, `--s3-no-head` or not.
upload() {
  local path=$1 name=$2 status=0
  log "uploading $(stat -c %s "$path") bytes to $B2_BUCKET as $name"
  "$RCLONE" copyto --no-check-dest --s3-no-head --multi-thread-streams 1 \
    "$path" "bucket:$B2_BUCKET/$name" || status=$?
  (( status == 0 )) || die "rclone failed ($status): its lines above say what B2 answered, and whether the bucket holds $name is not known here"
}

main() {
  local stamp name
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  name="$B2_PREFIX/$stamp.dump.age"
  # Not `local`: the trap runs after this function has returned, and after
  # an `exit` from any depth below it.
  spool=$(mktemp -d "$SPOOL/state-dump.XXXXXX")
  trap 'rm -rf "$spool"' EXIT
  dump "$spool" "$spool/state.dump.age"
  upload "$spool/state.dump.age" "$name"
  log "uploaded $name"
}

case ${1-} in
  '') main ;;
  count-stacks) count_stacks ;;
  *) die "unknown mode: $1" ;;
esac
