#!/bin/sh
# The authentication canary's run, which `kluster.components.apps.authelia`
# mounts into its CronJob. Shell because the curl image it runs in carries no
# other interpreter.
#
# It requests the canary's protected path with no credential on both roads to
# the portal's name: from outside, at the public name wherever that resolves,
# and at home, under the same name at the home Gateway's address. The run
# passes where both are refused, by a 401 or a 302 to the portal. Anything
# else on either -- the target's own answer, an error from the gateway or the
# proxy, no answer at all -- fails the run, which is what the scheduled-job
# family's alerts read. The names are variables the CronJob sets: CANARY_HOST,
# CANARY_HOME, CANARY_PATH and CANARY_PORTAL.
#
# A request is made again while nothing answers it, so that a loss of the
# home uplink of some seconds fails no run, and after a status curl takes for
# transient (408, 429, 500, 502, 503, 504, 522 or 524), whose last one is the
# answer the run reads.
# Every other answer is read at once. Each try lasts longer than the 10 s
# Envoy waits for the portal, so a check that is dropped arrives as its 403.
# The last try begins at most 30 + 2 s after the first and ends 12 s later,
# inside the minute the CronJob gives a run, which both roads fit in because
# they are asked at once.
set -u

url="https://${CANARY_HOST}${CANARY_PATH}"

# ask <road> [<curl option>...]: whether that road refuses the request.
ask() {
    road=$1
    shift
    echo "auth-canary: ${road}: requesting ${url} with no credential, for up to 44 s while nothing answers"
    if ! answer=$(curl --silent --show-error --output /dev/null --max-time 12 \
        --retry 15 --retry-delay 2 --retry-max-time 30 --retry-all-errors \
        --write-out '%{http_code} %{redirect_url} %{errormsg}' "$@" "${url}"); then
        # Behind the status and an empty address, the error of the last try.
        echo "auth-canary: ${road}: FAILED — no answer from ${url}: ${answer#* * }"
        return 1
    fi
    code=${answer%% *}
    location=${answer#* }
    location=${location%% *}

    case "${code}" in
    401)
        echo "auth-canary: ${road}: ok — refused with 401"
        return 0
        ;;
    302)
        case "${location}" in
        "${CANARY_PORTAL}"/*)
            echo "auth-canary: ${road}: ok — refused with a redirect to the portal"
            return 0
            ;;
        esac
        ;;
    esac
    echo "auth-canary: ${road}: FAILED — answered ${code} ${location}"
    return 1
}

ask outside &
outside=$!
ask home --resolve "${CANARY_HOST}:443:${CANARY_HOME}" &
home=$!

failed=0
wait "${outside}" || failed=1
wait "${home}" || failed=1
exit "${failed}"
