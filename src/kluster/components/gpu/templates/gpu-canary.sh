#!/bin/sh
# The GPU canary's run, which `kluster.components.gpu.canary` mounts into its
# CronJob. Shell because busybox's image, which it runs in, carries no other
# interpreter.
#
# It passes when some render node under /dev/dri is a character device that
# it opens for reading, as the non-root user the pod runs as. A render node
# that is missing, or that it may not open, fails the run, which is what the
# scheduled-job family's alerts read. Each open is in a subshell, so a refused
# one is a status to read rather than an error that ends the run.
set -u

user="uid $(id -u), gid $(id -g)"
found=
for node in /dev/dri/renderD*; do
    [ -c "${node}" ] || continue
    found="${found} ${node}"
    if (true < "${node}") 2>/dev/null; then
        echo "gpu-canary: ok — opened ${node} for reading as ${user}"
        exit 0
    fi
done
ls -ln /dev/dri 2>&1
if [ -z "${found}" ]; then
    echo "gpu-canary: FAILED — no render node under /dev/dri"
else
    echo "gpu-canary: FAILED — could not open${found} for reading as ${user}"
fi
exit 1
