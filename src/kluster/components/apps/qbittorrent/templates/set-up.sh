#!/bin/sh
# qui's first state, made whole at each start of its pod by the init container
# that `kluster.components.apps.qbittorrent.qui` declares. Shell because qui's
# image carries no other interpreter.
#
# qui reads from its configuration neither an account, nor the server it is the
# page of, nor its rules, and takes the first from its command line and the
# others from its API alone. So the run makes the one local account, starts qui
# where the pod alone reaches it, signs in, adds the server, sets each rule,
# signs out and stops qui. What that leaves in STATE is what the pod's other
# container serves from.
#
# It starts from nothing, whatever an earlier run left there. Each step is
# named before it is taken, and the last line of a run that failed names the
# one it failed at. The names are variables the pod sets: STATE, ACCOUNT,
# ACCOUNT_PASSWORD, SERVER_NAME, SERVER_URL, QB_API_KEY and RULES, the directory
# that holds each rule as qui's API takes it, beside the ones qui itself reads.
# No value of either secret is an argument of a command, or
# is printed.
set -eu

url="http://${QUI__HOST}:${QUI__PORT}"
session=/dev/shm/session
server=
step=

ended() {
    status=$?
    if [ "${status}" -ne 0 ]; then
        echo "set-up: FAILED at: ${step}"
        [ -z "${server}" ] || kill "${server}" 2>/dev/null || true
    fi
    exit "${status}"
}
trap ended EXIT

next() {
    step=$1
    echo "set-up: ${step}"
}

# ask <path> <body>: posts the JSON body, `@-` for the standard input's. What
# qui says is printed where it refuses. It takes a request that changes
# something only with the header a page of another origin cannot send.
ask() {
    answer=$(curl --silent --show-error --fail-with-body --max-time 30 \
        --cookie "${session}" --cookie-jar "${session}" \
        --header 'Content-Type: application/json' --header 'X-Requested-With: set-up' \
        --data "$2" "${url}$1") || {
        echo "set-up: qui answered: ${answer}"
        return 1
    }
}

next 'emptying the state'
find "${STATE:?}" -mindepth 1 -delete

next "making the account ${ACCOUNT}"
echo "${ACCOUNT_PASSWORD}" | qui create-user --config-dir "${STATE}" --username "${ACCOUNT}"

next 'starting qui, where the pod alone reaches it, and waiting for its answer, for up to a minute'
qui serve --config-dir "${STATE}" &
server=$!
# An attempt is bounded too: one that connects and gets no answer is no retry's.
curl --silent --show-error --fail --output /dev/null --max-time 10 \
    --retry 60 --retry-delay 1 --retry-max-time 60 --retry-connrefused "${url}/healthz/readiness"

next 'signing in'
printf '{"username":"%s","password":"%s"}' "${ACCOUNT}" "${ACCOUNT_PASSWORD}" | ask /api/auth/login @-

next "adding the server ${SERVER_NAME} at ${SERVER_URL}"
printf '{"name":"%s","host":"%s","apiKey":"%s","hasLocalFilesystemAccess":true}' \
    "${SERVER_NAME}" "${SERVER_URL}" "${QB_API_KEY}" | ask /api/instances @-

for rule in "${RULES}"/rule-*.json; do
    next "setting the rule ${rule##*/}"
    # A state that is new gives its first server this number.
    ask /api/instances/1/automations "@${rule}"
done

next 'signing out and stopping qui'
ask /api/auth/logout '{}'
kill "${server}"
wait "${server}"

echo 'set-up: done'
