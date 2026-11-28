#!/usr/bin/bash
# Dump the Pulumi state, verify it, encrypt it to the age recipients, upload to B2.
#
# Runs on the appliance from a systemd timer (physical/state-backend.md §5).
# Shell rather than Python because the box has no interpreter: Fedora CoreOS
# ships none, and nothing is installed here beyond the age binary
# `age-install.service` fetches. Everything else this uses -- bash, coreutils,
# curl, jq, gawk, sed, podman -- is in the image (state-backend.md §1
# names the rule, and the test that holds the template to it).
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
# The upload credential holds `writeFiles` alone -- it cannot list, read, or
# delete, which is why the bucket is addressed by id (listing is not permitted)
# and why pruning is a bucket lifecycle rule rather than this script's job.
#
# `state-dump count-stacks` reads what `pg_restore --data-only` prints on
# standard input and prints how many stack checkpoints its rows hold: the
# parser below, reachable on its own so the suite can hold it to the
# operator's copy of the grammar. It reads `$PG_DATABASE` as the run does.
#
# Every stage announces itself before it starts. The journal is this box's
# only trace, and a run that hangs says where it hangs only if the stage
# said so first.
#
# **A B2 call that fails is tried again, by `curl` itself, for up to
# `RETRY_TIME` seconds**, in the form the cluster's backup client states for
# its own calls (`components/backup/shell/b2.sh`, whose header has the whole
# reasoning). The box sources nothing of this repository, so `b2()` below
# writes that form out again. B2 is across the internet from the box, and a
# lookup that fails, a connection refused, reset or timed out, an answer cut
# off and a 5xx are the network's or B2's moment rather than a finding, while
# a run that fails on one leaves a day without a dump. So every call hands
# `curl` `--retry` with `--retry-all-errors`, under `--fail-with-body`:
# `--retry` alone tries again only what `curl` counts transient, and
# `--retry-all-errors` adds every other error, an empty reply and an answer
# cut off among them, and with them B2's refusals, which therefore stop the
# run once the time is spent rather than at once. `--retry-max-time` is that
# time, and the count `--retry` takes is set past any the time allows, so the
# time is the one bound. Between tries `curl` waits a second, doubling each
# time (`RETRY_DELAY` 0 is `curl`'s own backoff), and says so first, in a
# `Warning: Problem … Retrying in <n> seconds` line on standard error that
# reaches the journal; the calls run under `--no-progress-meter` because `-s`
# mutes that line. `curl` throws away what a failed try wrote only where it
# writes to a file of its own, so every answer is written with `-o` to a file
# of its own in the run's spool directory, and read from there: captured from
# standard output, a cut-off answer and the next try's would run together.

set -euo pipefail

# Version 4 of B2's native API, for both calls before the upload. The key the
# `state-backend` stack mints for this box is confined to the dump bucket
# through `bucketIds`, which makes it what B2 calls a multi-bucket application
# key, and B2 authorizes one of those on `b2_authorize_account` v4 alone
# ("Native API Versions" in B2's documentation). On v3 it answers
# `bad_request`, "This request is not currently supported on API version
# number 3" (Aetf/kluster-ops#665). A key minted with a single `bucketId`
# authorizes on v4 as well. v4's answer carries `apiInfo.storageApi.apiUrl` and
# `authorizationToken`, and `b2_get_upload_url`, which B2 documents as a GET
# with a `bucketId` query parameter, accepts the POST with a JSON body that
# `upload` sends (both operations' reference pages).
NATIVE_API_PATH='b2api/v4'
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
# case's own, where B2 is a stand-in on the loopback, and where a retry waits
# a hundredth of a second rather than `curl`'s backoff and a call that keeps
# failing gives up within a second. The unit sets none of them: it spools to
# the host's /var/tmp, it reads the template's recipients file and the age that
# `age-install.service` pins, it authorizes at the host B2 documents
# `b2_authorize_account` under -- the one host the script knows before B2
# names the account's own -- and its calls retry for two minutes.
SPOOL=${STATE_DUMP_SPOOL:-/var/tmp}
RECIPIENTS=${STATE_DUMP_RECIPIENTS:-/etc/kluster/age-recipients.txt}
AGE=${STATE_DUMP_AGE:-/opt/bin/age}
B2_API=${STATE_DUMP_B2_API:-https://api.backblazeb2.com}
RETRY_TIME=${STATE_DUMP_RETRY_TIME:-120}
RETRY_DELAY=${STATE_DUMP_RETRY_DELAY:-0}
AUTHORIZE_URL="$B2_API/$NATIVE_API_PATH/b2_authorize_account"

# Past any count of tries `RETRY_TIME` allows, so the time is the one bound
# (the header). A failing call ends within `RETRY_TIME` and one try more,
# under its own `--max-time`: 240 s for each control call and 720 s for the
# upload, 20 minutes for the three, which the unit's `TimeoutStartSec=`
# leaves room for (butane.yaml.j2).
RETRY_COUNT=1000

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

# One B2 call, `b2 <answer> <deadline> <authorization> <curl argument>...`,
# which writes B2's answer to the file `<answer>`, each try cut off after
# `<deadline>` seconds and the call tried again for up to `RETRY_TIME` (the
# header). `<authorization>` is the `Authorization` header's value rather than
# the whole header line. All three calls are JSON-in/JSON-out, the upload
# included; curl's `--fail-with-body` keeps B2's error document in the answer's
# file, whose `code` is the diagnosis a bare status would lose. A call that
# keeps failing stops the run naming its operation, with that document where
# the last try got one, and otherwise with `curl`'s exit, beside what `curl`
# said on standard error just before.
#
# **No credential is ever an argument** (credentials.md §4): an argument is in
# the process table, which every account on the box reads through `/proc`. So
# each call's `Authorization` header -- the key itself on the first call, a
# token B2 handed back on the others -- reaches curl on its standard input,
# which `-H @-` reads headers from, and the shell's own here-string writes it
# there. Standard input is therefore spoken for, and no curl argument a caller
# passes may read it (`--data @-`, `-T -`): `-H @-` has already read it to its
# end, so the request would go out with an empty body. `curl` reads it once,
# as it parses its arguments, and every try sends what it read. Every other
# tool that touches the key takes it on standard input too, and the answers
# that carry B2's tokens are files in the run's spool directory, which
# `mktemp -d` made the run's own.
b2() {
  local answer=$1 deadline=$2 authorization=$3
  shift 3
  # The operation, named by the URL's last segment without its query: every
  # caller ends its arguments with the URL.
  local url=${!#} call status=0
  call=${url%%\?*}
  call=${call##*/}
  curl --no-progress-meter --fail-with-body --max-time "$deadline" \
    --retry "$RETRY_COUNT" --retry-all-errors --retry-max-time "$RETRY_TIME" --retry-delay "$RETRY_DELAY" \
    -o "$answer" -H @- "$@" <<< "Authorization: $authorization" || status=$?
  # 22 is `curl`'s exit for an HTTP error, whose body `--fail-with-body` kept.
  if (( status == 22 )) && [[ -s $answer ]]; then die "B2 refused $call: $(< "$answer")"; fi
  (( status == 0 )) || die "$call still failed after ${RETRY_TIME} s of tries (curl exit $status)"
}

upload() {
  local spool=$1 path=$2 name=$3
  local basic api_url token upload_url upload_token sha1 encoded
  local account="$spool/b2-account.json" target="$spool/b2-upload-url.json"

  # HTTP basic authentication, as B2 documents `b2_authorize_account`: the key
  # id and the key, joined by a colon and base64-encoded. `printf` is the
  # shell's own, and jq reads the pair on its standard input.
  log 'authorizing with B2'
  basic=$(printf '%s:%s' "$B2_KEY_ID" "$B2_KEY" | jq -Rr '@base64')
  b2 "$account" 120 "Basic $basic" "$AUTHORIZE_URL"
  api_url=$(jq -er '.apiInfo.storageApi.apiUrl' < "$account")
  token=$(jq -er '.authorizationToken' < "$account")

  # Addressed by id: the writeFiles-only key cannot resolve a bucket name.
  log 'asking B2 for an upload URL'
  b2 "$target" 120 "$token" -H 'Content-Type: application/json' \
    --data "$(jq -cn --arg id "$B2_BUCKET_ID" '{bucketId: $id}')" \
    "$api_url/$NATIVE_API_PATH/b2_get_upload_url"
  upload_url=$(jq -er '.uploadUrl' < "$target")
  upload_token=$(jq -er '.authorizationToken' < "$target")

  # The object name is percent-encoded with its slashes kept: they are the
  # object's path separator in B2, and `@uri` alone would encode them too.
  encoded=$(jq -rn --arg name "$name" '$name | @uri' | sed 's|%2F|/|g')
  sha1=$(sha1sum "$path" | cut -d ' ' -f 1)
  log "uploading $(stat -c %s "$path") bytes as $name"
  b2 "$spool/b2-uploaded.json" 600 "$upload_token" -H "X-Bz-File-Name: $encoded" \
    -H 'Content-Type: application/octet-stream' -H "X-Bz-Content-Sha1: $sha1" \
    --data-binary "@$path" "$upload_url"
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
  upload "$spool" "$spool/state.dump.age" "$name"
  log "uploaded $name"
}

case ${1-} in
  '') main ;;
  count-stacks) count_stacks ;;
  *) die "unknown mode: $1" ;;
esac
