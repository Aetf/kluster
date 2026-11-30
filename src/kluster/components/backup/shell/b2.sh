# The backup bucket, read and written through B2's native API with `curl`.
# Sourced by the scripts that run in curl's image, or in one built on it, for
# what their tools do not do themselves: the metrics stores' scripts
# (`components.monitoring.stores`), for whether a prefix holds any file and a
# small file read or written beside a backup, which `vmbackup` and `vmrestore`
# do not do; and the etcd restore-verify (`components.backup.etcd`), for the
# newest snapshot's name and its download.
#
# It authenticates with the key its consumer runs under, from the fields
# restic reads a key from, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`: a
# store's writer key, or the etcd snapshots' reader key. Each key is
# restricted to one bucket, so the authorization answers with that bucket's
# id, and with its name where B2 states one.
#
# **Every call is version 4 of the native API.** Each key is restricted
# through `bucketIds`, which makes it what B2 calls a multi-bucket application
# key, and B2 authorizes one of those on `b2_authorize_account` v4 alone,
# answering an earlier version with an error. v4's answer keeps the key's
# restriction under `apiInfo.storageApi.allowed`, whose `buckets` lists each
# bucket as an `id` and a `name`, beside that object's `apiUrl` and
# `downloadUrl`; the token is `authorizationToken`, at the top
# (https://www.backblaze.com/apidocs/b2-authorize-account). A key restricted
# with a single `bucketId` authorizes on v4 as well. The calls after it are on
# v4 too: a new version serves every call, and those it did not change behave
# under it as under the version before ("Native API Versions",
# https://www.backblaze.com/docs/cloud-storage-native-api-versions), and v4 is
# the version their reference pages describe. Those pages describe
# `b2_list_file_names`, `b2_get_upload_url` and `b2_download_file_by_id` as
# GETs that still take a POST whose JSON body carries the parameters, which is
# what is sent here; a download by id goes to `downloadUrl`, the others to
# `apiUrl`. `b2_upload_file` goes to the address `b2_get_upload_url` answers,
# and a download by name to `downloadUrl` under no version at all.
#
# **The bucket's name is optional, its id is not.** The answer lists each
# bucket's `name` beside its `id`, and B2's own example answers `null` for a
# name without saying when it does. Every call here but the download by name
# addresses the bucket by its id, so a key is refused only where its bucket has
# no id, and `b2_cat`, the download by name, refuses where no name was given.
#
# **No credential is ever an argument.** A process's arguments are readable
# by every process on the node that sees its PID, while its environment and the
# files under `WORK` are readable by its own user alone. So the key and the
# tokens B2 hands back are written, by the shell's own `printf`, into header
# files under `WORK`, which `curl` reads with `-H @<file>`, and the answers
# that carry the tokens are written there by `curl`; every other tool takes
# them on its standard input. The files are the user's own alone.
#
# **A call that fails is tried again, by `curl` itself, for up to
# `RETRY_TIME` seconds.** The bucket is across the internet from every node,
# so a lookup that fails, a connection refused, reset or timed out, an answer
# cut off and a 5xx are the network's or B2's moment rather than a finding,
# and a run that fails on one waits a whole period for the next. Every call
# here but the upload, which B2 asks to have tried at a new address (below),
# goes through `fetch`, which hands `curl` `--retry` with
# `--retry-all-errors`, under `--fail`. `--retry` alone tries again only what
# `curl` counts transient, a timeout, a failed lookup, a 408, a 429 and the
# 5xx of an overloaded server or gateway (`--retry` in `curl`'s manual);
# `--retry-all-errors` adds every other error, a connection closed or
# reset and an answer cut off among them, and with them B2's refusals, a wrong
# key's 401 and a missing file's 404, which therefore fail once the time is
# spent rather than at once. `--retry-max-time` is that time, and the count
# `--retry` takes as well is set past any the time allows, so the time is the
# one bound. Each try is still cut off after `CALL_TIMEOUT` seconds, so a call
# that keeps failing ends within `RETRY_TIME` and one try more, three minutes,
# a fraction of the deadline of every job that sources this (the shortest,
# `conventions.schedule.ETCD_RESTORE_VERIFY`'s, is 20 minutes): a run whose
# calls keep failing ends with its own failure, which names the call, and not
# at its deadline. Between tries `curl` waits a second, doubling each time
# (`RETRY_DELAY` unset, which hands it `--retry-delay 0`), and says so before
# it waits, in a `Warning: Problem … Retrying in <n> seconds` line on standard
# error; the calls run under `--no-progress-meter` because `-s` mutes that
# line. `curl` throws away what a failed try wrote only where it writes to a
# file of its own (`--retry-all-errors` in `curl`'s manual), so every answer
# is written to a file under `WORK`, and read from there.
#
# **An upload that fails goes to a new address.** `b2_upload_file` goes to
# the address `b2_get_upload_url` hands out, one of B2's servers, with the
# upload token that call hands out beside it, and B2's contract for it is
# that a failure of the upload itself is answered with a new address and
# another try, up to five addresses
# (https://www.backblaze.com/docs/cloud-storage-upload-files-with-the-native-api):
# a connection that cannot be made or times out, a broken pipe while
# sending, a timeout waiting for the answer, a 408 and any 5xx; and a 401
# whose code is `expired_auth_token` or `bad_auth_token`, an upload token
# expired or not valid, which the operation's reference answers with "Call
# b2_get_upload_url again to get a new one"
# (https://www.backblaze.com/apidocs/b2-upload-file). A 429 is B2 asking for
# fewer requests, which that page's example code answers by waiting longer
# each time before it tries again; so does `b2_put`, waiting `RETRY_DELAY`
# seconds before the first new address a 429 asks for, or a second where
# that is 0, and twice as long before each next one. Every other answer is a
# problem with the request that another try does not mend, a 401
# `unauthorized` among them: a token that is valid and not allowed the call.
# Trying the same address again is what that contract rules out, so the
# upload is the one call `fetch` does not make: `b2_put` hands each try to
# `curl` once, with no `--retry` and no `--fail`, so that any HTTP answer
# exits 0 with B2's body in a file of its own, and `curl` writes the status
# of the last answer it read on its standard output (`--write-out
# '%{http_code}'`), `000` where none came. A final status, 200 or above, is
# B2's verdict on the request, read as the contract reads it. A try that
# brings back no status, or only the interim `100 Continue` that `curl`
# waits for before it sends a large body, the connection then closed or
# broken before a final answer (a non-zero exit), or a 2xx whose answer was
# cut off (a non-zero exit too), is a failure of the connection, which the
# contract names in each of the forms it lists, and in any form leaves the
# request unjudged. Before each new address `b2_put` says which address failed and
# why, below the line `curl` writes for a connection's failure. The requests
# for an address are calls like any other, through `fetch`.
#
# **`b2_put` asks for a new address only within `RETRY_TIME` of its first**,
# beside the count, and a 429's wait comes before that check. A round is one
# request for an address, which ends within `RETRY_TIME` and one try more
# like every call, and one upload try, cut off after `CALL_TIMEOUT`; so a
# `b2_put` that keeps failing ends within twice `RETRY_TIME` and twice
# `CALL_TIMEOUT`, six minutes, where five rounds of whole calls could take
# twenty. The one job that uploads, the history store's backup, runs it after
# `vmbackup` under a deadline of 25 minutes
# (`conventions.schedule.METRICS_BACKUPS`).
#
# Every function fails, naming what it could not read, where B2 does not
# answer within that time.

umask 077
B2_API=${B2_API:-https://api.backblazeb2.com}
CALL_TIMEOUT=${CALL_TIMEOUT:-60}
RETRY_TIME=${RETRY_TIME:-120}
RETRY_DELAY=${RETRY_DELAY:-0}
RETRY_COUNT=1000
UPLOAD_ADDRESSES=5
B2_VERSION=v4

# json_field NAME: the string value under NAME in the JSON object on stdin,
# whose names each occur once in the answers read here.
json_field() {
	tr -d '\n' | sed -n "s/.*\"$1\": *\"\([^\"]*\)\".*/\1/p"
}

# json_strings NAME: every string value under NAME in the JSON object on
# stdin, one a line, in the order they occur. For a name that occurs once in
# each entry of an array and nowhere else, whose values hold no quote.
json_strings() {
	tr -d '\n' | grep -o "\"$1\": *\"[^\"]*\"" | sed "s/^\"$1\": *\"\(.*\)\"\$/\1/"
}

# json_buckets: the entries of the `buckets` array in the JSON object on stdin,
# one a line, each the text inside its braces, and nothing where the array is
# empty, `null` or absent. An entry holds a bucket's `id` and `name` alone, each
# a string or `null`, and neither holds a bracket, a brace or a quote: a name
# is letters, digits, hyphens and periods (`b2_create_bucket`), and an id is
# letters and digits. So the array ends at the first `]` after it opens, and
# each entry at its first `}`.
json_buckets() {
	tr '\n\r\t' '   ' | sed -n 's/.*"buckets" *: *\[\([^]]*\)\].*/\1/p' | tr '}' '\n' | sed -n 's/^[ ,]*{//p'
}

# fetch FILE CURL ARGUMENT...: what `curl` receives for its arguments, written
# to FILE, each try cut off after `CALL_TIMEOUT` seconds and the call tried
# again for up to `RETRY_TIME`. The consumers' own calls go through it too:
# `backup-check.sh`'s read of its store's rows.
fetch() {
	file=$1
	shift
	curl --no-progress-meter --fail --max-time "$CALL_TIMEOUT" \
		--retry "$RETRY_COUNT" --retry-all-errors --retry-max-time "$RETRY_TIME" --retry-delay "$RETRY_DELAY" \
		-o "$file" "$@"
}

# b2_call HEADERS URL [CURL OPTION...]: the body B2 answers URL with, the
# headers read from the file HEADERS.
b2_call() {
	headers=$1
	url=$2
	shift 2
	fetch "$WORK/b2-answer" -H "@$headers" "$@" "$url" && cat "$WORK/b2-answer"
}

# b2_authorize: authorize the key, setting B2_API_URL, B2_DOWNLOAD_URL,
# B2_BUCKET_ID and B2_BUCKET_NAME, the last empty where the answer names no
# bucket, and writing the account's token into the header file every later
# call reads.
b2_authorize() {
	basic=$(printf '%s:%s' "$AWS_ACCESS_KEY_ID" "$AWS_SECRET_ACCESS_KEY" | base64 | tr -d '\n')
	printf 'Authorization: Basic %s\n' "$basic" >"$WORK/b2-key"
	if ! answer=$(b2_call "$WORK/b2-key" "$B2_API/b2api/$B2_VERSION/b2_authorize_account"); then
		echo "the backup bucket refused the key, or did not answer" >&2
		return 1
	fi
	token=$(printf '%s' "$answer" | json_field authorizationToken)
	B2_API_URL=$(printf '%s' "$answer" | json_field apiUrl)
	B2_DOWNLOAD_URL=$(printf '%s' "$answer" | json_field downloadUrl)
	if [ -z "$token" ] || [ -z "$B2_API_URL" ] || [ -z "$B2_DOWNLOAD_URL" ]; then
		echo "the backup bucket's authorization named no token or address" >&2
		return 1
	fi
	# One entry a line, and command substitution strips the last line's
	# newline, so a single entry holds none.
	buckets=$(printf '%s' "$answer" | json_buckets)
	case $buckets in
	'')
		echo "the backup bucket's authorization restricts the key to no bucket, where it is restricted to one" >&2
		return 1
		;;
	*'
'*)
		echo "the backup bucket's authorization restricts the key to more than one bucket, where it is restricted to one" >&2
		return 1
		;;
	esac
	B2_BUCKET_ID=$(printf '%s' "$buckets" | json_field id)
	B2_BUCKET_NAME=$(printf '%s' "$buckets" | json_field name)
	if [ -z "$B2_BUCKET_ID" ]; then
		echo "the backup bucket's authorization named no id for the key's bucket" >&2
		return 1
	fi
	printf 'Authorization: %s\nContent-Type: application/json\n' "$token" >"$WORK/b2-account"
}

# b2_listed PREFIX: prints `yes` where the bucket holds a current file whose
# name starts with PREFIX, and `no` where it holds none.
b2_listed() {
	if ! answer=$(b2_call "$WORK/b2-account" "$B2_API_URL/b2api/$B2_VERSION/b2_list_file_names" \
		--data "{\"bucketId\":\"$B2_BUCKET_ID\",\"prefix\":\"$1\",\"maxFileCount\":1}"); then
		echo "the backup bucket did not list $1" >&2
		return 1
	fi
	case $answer in
	*'"fileName"'*) echo yes ;;
	*) echo no ;;
	esac
}

# b2_newest PREFIX START: the id and the name of the last current file whose
# name starts with PREFIX and sorts at START or after, separated by a space,
# and nothing where there is none. B2 lists names in order and answers a page
# at a time, naming where the next page starts, so the last name is the last
# page's last.
b2_newest() {
	newest=
	start=$2
	while :; do
		if ! answer=$(b2_call "$WORK/b2-account" "$B2_API_URL/b2api/$B2_VERSION/b2_list_file_names" \
			--data "{\"bucketId\":\"$B2_BUCKET_ID\",\"prefix\":\"$1\",\"startFileName\":\"$start\",\"maxFileCount\":1000}"); then
			echo "the backup bucket did not list $1 from $start" >&2
			return 1
		fi
		name=$(printf '%s' "$answer" | json_strings fileName | tail -n 1)
		if [ -n "$name" ]; then
			newest="$(printf '%s' "$answer" | json_strings fileId | tail -n 1) $name"
		fi
		start=$(printf '%s' "$answer" | json_field nextFileName)
		[ -n "$start" ] || break
	done
	[ -z "$newest" ] || printf '%s\n' "$newest"
}

# b2_fetch_id ID FILE: the contents of the file whose id is ID, written to FILE.
b2_fetch_id() {
	if ! fetch "$2" -H "@$WORK/b2-account" --data "{\"fileId\":\"$1\"}" \
		"$B2_DOWNLOAD_URL/b2api/$B2_VERSION/b2_download_file_by_id"; then
		echo "the backup bucket did not return the file $1" >&2
		return 1
	fi
}

# b2_cat NAME: the contents of the current file NAME.
b2_cat() {
	if [ -z "$B2_BUCKET_NAME" ]; then
		echo "the backup bucket's authorization named no bucket, and $1 is read by its bucket's name" >&2
		return 1
	fi
	if ! b2_call "$WORK/b2-account" "$B2_DOWNLOAD_URL/file/$B2_BUCKET_NAME/$1"; then
		echo "the backup bucket did not return $1" >&2
		return 1
	fi
}

# b2_put NAME FILE: the contents of FILE as the current file NAME, tried at a
# new upload address where an upload fails as B2 names (the header).
b2_put() {
	sha=$(sha1sum <"$2" | cut -d ' ' -f 1)
	if [ -z "$sha" ]; then
		echo "$2 could not be read to upload as $1" >&2
		return 1
	fi
	started=$(date +%s)
	address=1
	pause=$(awk -v delay="$RETRY_DELAY" 'BEGIN { print (delay > 0 ? delay : 1) }')
	while :; do
		if ! answer=$(b2_call "$WORK/b2-account" "$B2_API_URL/b2api/$B2_VERSION/b2_get_upload_url" \
			--data "{\"bucketId\":\"$B2_BUCKET_ID\"}"); then
			echo "the backup bucket gave no address to upload $1 to" >&2
			return 1
		fi
		upload_url=$(printf '%s' "$answer" | json_field uploadUrl)
		upload_token=$(printf '%s' "$answer" | json_field authorizationToken)
		if [ -z "$upload_url" ] || [ -z "$upload_token" ]; then
			echo "the backup bucket's answer for an address to upload $1 to named no address or token" >&2
			return 1
		fi
		printf 'Authorization: %s\nX-Bz-File-Name: %s\nContent-Type: text/plain\nX-Bz-Content-Sha1: %s\n' \
			"$upload_token" "$1" "$sha" >"$WORK/b2-upload"
		rm -f "$WORK/b2-uploaded"
		exit_status=0
		status=$(curl --no-progress-meter --max-time "$CALL_TIMEOUT" -H "@$WORK/b2-upload" --data-binary "@$2" \
			-o "$WORK/b2-uploaded" --write-out '%{http_code}' "$upload_url") || exit_status=$?
		code=
		[ ! -s "$WORK/b2-uploaded" ] || code=$(json_field code <"$WORK/b2-uploaded")
		case $status in
		2??)
			[ "$exit_status" -ne 0 ] || return 0
			why="its answer was cut off (curl exit $exit_status)"
			;;
		000 | 1??) why="no answer came (curl exit $exit_status)" ;;
		408 | 429 | 5??) why="it answered $status $code" ;;
		*)
			if [ "$status" != 401 ] || { [ "$code" != expired_auth_token ] && [ "$code" != bad_auth_token ]; }; then
				echo "the backup bucket refused $1: $status $code" >&2
				return 1
			fi
			why="its upload token is refused, $code"
			;;
		esac
		failed="the backup bucket did not take $1 at upload address $address of $UPLOAD_ADDRESSES: $why"
		if [ "$address" -ge "$UPLOAD_ADDRESSES" ]; then
			echo "$failed, the last address to try" >&2
			return 1
		fi
		if [ "$status" = 429 ]; then
			echo "$failed; waiting $pause seconds before asking for a new address" >&2
			sleep "$pause"
			pause=$(awk -v pause="$pause" 'BEGIN { print pause * 2 }')
		fi
		if [ $(($(date +%s) - started)) -ge "$RETRY_TIME" ]; then
			echo "$failed, and the $RETRY_TIME seconds to ask for another are spent" >&2
			return 1
		fi
		echo "$failed; asking for a new address, $((address + 1)) of $UPLOAD_ADDRESSES" >&2
		address=$((address + 1))
	done
}
