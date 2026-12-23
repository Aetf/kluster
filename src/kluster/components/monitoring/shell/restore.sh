#!/bin/sh
# The restore of a VictoriaMetrics store, the second of its pod's two init
# containers, in `vmrestore`'s image (`components.monitoring.stores`). The
# arguments are the `vmrestore` command, run where `restore-check.sh`, the
# first, decided `restore` in `WORK/decision`. A decision that is neither
# `restore` nor `start` fails, so the store does not start.
#
# Either way, the store's data directory, `DATA`, is then opened to its group,
# which the store's backup reads it by: `vmrestore` writes files their owner
# alone may read. A file's owner and what other users may do with it stay as
# they were. The store does not start where this fails.
set -eu
# A pod made before this script read `DATA` does not set it, and mounts its
# data where the operator mounts every store's (`stores.DATA_DIR`).
DATA=${DATA:-/victoria-metrics-data}

decision=$(cat "$WORK/decision")
case $decision in
restore) "$@" ;;
start) echo "the store starts without a restore" ;;
*)
	echo "no decision on whether to restore the store" >&2
	exit 1
	;;
esac

echo "giving the group of $DATA read on what it holds"
chmod -R g+rX "$DATA"
