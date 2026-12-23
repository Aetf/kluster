#!/bin/sh
# The authentication canary's run, which `kluster.components.apps.authelia`
# mounts into its CronJob. Shell because the curl image it runs in carries no
# other interpreter.
#
# It requests the canary's protected path with no credential, at the portal's
# public name wherever that resolves, and passes on a refusal alone: a 401, or
# a 302 to the portal. Anything else -- the target's own answer, an error from
# the gateway or the proxy, no answer at all -- fails the run, which is what
# the scheduled-job family's alerts read. The names are variables the CronJob
# sets: CANARY_HOST, CANARY_PATH and CANARY_PORTAL.
#
# The request is made again while nothing answers it, so that a loss of the
# home uplink of some seconds fails no run, and after a status curl takes for
# transient (408, 429, 500, 502, 503, 504, 522 or 524), whose last one is the
# answer the run reads.
# Every other answer is read at once. Each try lasts longer than the 10 s
# Envoy waits for the portal, so a check that is dropped arrives as its 403.
# The last try begins at most 30 + 2 s after the first and ends 12 s later,
# inside the minute the CronJob gives a run.
set -u

url="https://${CANARY_HOST}${CANARY_PATH}"
echo "auth-canary: requesting ${url} with no credential, for up to 44 s while nothing answers"
if ! answer=$(curl --silent --show-error --output /dev/null --max-time 12 \
    --retry 15 --retry-delay 2 --retry-max-time 30 --retry-all-errors \
    --write-out '%{http_code} %{redirect_url}' "${url}"); then
    echo "auth-canary: FAILED — no answer from ${url}"
    exit 1
fi
code=${answer%% *}
location=${answer#* }

case "${code}" in
401)
    echo "auth-canary: ok — refused with 401"
    exit 0
    ;;
302)
    case "${location}" in
    "${CANARY_PORTAL}"/*)
        echo "auth-canary: ok — refused with a redirect to the portal"
        exit 0
        ;;
    esac
    ;;
esac
echo "auth-canary: FAILED — answered ${code} ${location}"
exit 1
