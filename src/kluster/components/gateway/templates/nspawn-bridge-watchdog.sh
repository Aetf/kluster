#!/bin/bash
# Nspawn bridge watchdog (worker for units/nspawn-bridge-watchdog.service).
#
# systemd-nspawn's Bridge= enrolls each container's vb-* veth into its bridge
# at start, but on this firmware the veth can come back detached after a
# container restart. This watchdog re-attaches any vb-* interface whose
# master is not the bridge named in its container's .nspawn file.
#
# nspawn names a port `vb-` and its machine's name. A port whose whole name fits
# an interface name is matched to its machine by it. A longer one is shortened
# by nspawn (systemd.net-naming-scheme(7), v245), which says only what the
# machine's name begins with, so that port is matched from the machine's own end
# of the pair. A port no machine is found for is left as it is, with no bridge
# guessed for it, and is looked at again until its machine is found or the port
# is gone.

SETTINGS_DIR="/etc/systemd/nspawn"

# The longest name a network interface may have (IFNAMSIZ less its terminator).
IFNAME_MAX=15

# How long until the next look at a port no machine was found for. nspawn
# creates the port before it registers the machine with machined, so a port
# can be seen before its machine can be, and no link event need follow.
RETRY_SECONDS=5

# How long one question about one machine may take. The loop waits on each
# answer, and nothing of the unit's ends a wait: a machine that does not
# answer in time is one not found, and the others are still held to theirs.
LOOKUP_SECONDS=5

echo "Starting Nspawn Bridge Watchdog..."

# The link index of a running machine's port: the peer of `host0` in the
# network namespace of the machine's leader. Nothing for a machine that is
# not running, is not registered yet, or does not answer.
port_index() {
    local leader
    leader=$(timeout "$LOOKUP_SECONDS" machinectl show --property=Leader --value "$1" 2>/dev/null)
    [[ -n "$leader" ]] || return
    timeout "$LOOKUP_SECONDS" nsenter --target "$leader" --net -- ip -o link show host0 2>/dev/null |
        sed -n 's/^[0-9]*: host0@if\([0-9]*\):.*/\1/p'
}

# Every vb-* port on the device, one a line: its index, its name and its master,
# if it has one.
list_ports() {
    ip -o link show | awk '$2 ~ /^vb-/ {
        name = $2
        sub(/[@:].*/, "", name)
        master = ""
        for (i = 3; i < NF; i++) if ($i == "master") { master = $(i + 1); break }
        print $1 + 0, name, master
    }'
}

# The ports the last sweep found no machine for, and those the journal has.
unmatched=""
reported=""

# Hold every port to the bridge its machine's .nspawn file names. The ports are
# listed after the machines are asked, so a master is judged as it is now.
sweep() {
    local settings machine bridge port index name master
    # The machine and the bridge of each port, by the port's name where nspawn
    # left it whole, and by its link index where it did not.
    local -A machines=() bridges=()

    for settings in "$SETTINGS_DIR"/*.nspawn; do
        [[ -f "$settings" ]] || continue
        bridge=$(grep -i "^Bridge=" "$settings" | tail -n 1 | cut -d= -f2 | tr -d '[:space:]')
        [[ -n "$bridge" ]] || continue
        machine=$(basename "$settings" .nspawn)
        # nspawn changes no name that fits, and machine names are unique, so a
        # port of this name is this machine's, whether or not machined answers.
        port="vb-$machine"
        if [[ ${#port} -gt $IFNAME_MAX ]]; then
            port=$(port_index "$machine")
            [[ -n "$port" ]] || continue
        fi
        machines[$port]=$machine
        bridges[$port]=$bridge
    done

    unmatched=""
    while read -r index name master; do
        port=$name
        [[ -n "${bridges[$port]}" ]] || port=$index
        bridge=${bridges[$port]}
        if [[ -z "$bridge" ]]; then
            unmatched+=" $name"
        # A bridge that doesn't exist is skipped silently.
        elif [[ "$master" != "$bridge" ]] && ip link show "$bridge" >/dev/null 2>&1; then
            echo "FIX: Re-attaching $name (${machines[$port]}) to $bridge"
            ip link set dev "$name" master "$bridge"
        fi
    done < <(list_ports)

    if [[ -n "$unmatched" && "$unmatched" != "$reported" ]]; then
        echo "WAIT: No machine found for$unmatched, looking again every ${RETRY_SECONDS}s"
    fi
    reported=$unmatched
}

# One sweep for the ports already there, then one for each burst of kernel
# NEWLINK events. A sweep reads the present state of every port, so it answers
# all the events queued before it at once, the ones a slow lookup held back
# included; the events of its own re-attachments bring one more sweep, which
# finds nothing to do. --line-buffered ensures immediate pipe processing.
ip monitor link | grep -E --line-buffered '^[0-9]+: vb-' | {
    sweep </dev/null
    # `read` returns above 128 when its timeout passes, and 1 when the events
    # end, with the monitor or with the `grep`.
    while read -r ${unmatched:+-t "$RETRY_SECONDS"} _ || [[ $? -gt 128 ]]; do
        while read -r -t 0 && read -r _; do :; done
        sweep </dev/null
    done
    # The script would wait for a monitor that outlives the `grep`, hearing no
    # event, so it ends itself, for its unit to restart.
    kill $$
}
