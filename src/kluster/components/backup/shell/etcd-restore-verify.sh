#!/bin/sh
# The etcd restore-verify: the newest etcd snapshot in the backup bucket,
# restored into a scratch etcd that has to serve it (`components.backup.etcd`).
# It runs in the `etcd-age` image: curl's, with etcd's three binaries and `age`
# beside its busybox. It holds no key to the bucket: the fetch before it
# (`etcd-snapshot-fetch.sh`) has listed the bucket for the newest snapshot,
# downloaded it to `WORK/snapshot.age` and written its name to `WORK/name`.
#
# A recovery hands the newest snapshot to Talos' etcd, which restores it and
# starts a member on it, so a snapshot passes when the same steps succeed on
# it. Each step catches what the ones before it do not:
#
# 1. `decrypt` with the identity at `IDENTITY`: the snapshot is encrypted to
#    its recipient, which proves the recipient the snapshot job reads.
# 2. `restore` with `etcdutl`, which checks etcd's own hash at the snapshot's
#    end and refuses one that does not match.
# 3. `start` an etcd on the restored directory, on loopback alone, and wait
#    until it answers healthy, for `START_BOUND` seconds at most.
# 4. `key`: the restored keyspace holds `KEY`, so it is a Kubernetes cluster's
#    and not an empty one.
#
# Each step deletes what the one before it wrote once its own output exists,
# so `WORK`, held in memory, holds at most two copies of the database. Every
# failure ends the run with a line `FAILED <step>: …` naming the object, and a
# pass with a line `ok: …` naming it, its age, and its revision and key count.
set -eu

fail() {
	echo "FAILED $1: $2" >&2
	exit 1
}

etcd_pid=
stop_etcd() {
	if [ -n "$etcd_pid" ]; then
		kill "$etcd_pid" 2>/dev/null || :
		wait "$etcd_pid" 2>/dev/null || :
	fi
}
trap stop_etcd EXIT

client=http://127.0.0.1:$CLIENT_PORT
peer=http://127.0.0.1:$PEER_PORT
now=$(date -u +%s)
name=$(cat "$WORK/name")
stamp=${name#"$PREFIX/$CLUSTER-"}
stamp=${stamp%.snap.age}
taken=$(date -u -D '%Y-%m-%dT%H:%M:%SZ' -d "$stamp" +%s)

echo "decrypting $name"
age -d -i "$IDENTITY" -o "$WORK/snapshot.db" "$WORK/snapshot.age" ||
	fail decrypt "$name does not open with the identity at $IDENTITY, so it is not encrypted to the restore-verify's recipient"
rm -f "$WORK/snapshot.age"
status=$(etcdutl snapshot status "$WORK/snapshot.db" -w json) || fail restore "etcdutl cannot read $name as a snapshot"
revision=$(printf '%s' "$status" | sed -n 's/.*"revision": *\([0-9]*\).*/\1/p')
keys=$(printf '%s' "$status" | sed -n 's/.*"totalKey": *\([0-9]*\).*/\1/p')

echo "restoring $name, at revision $revision with $keys keys"
etcdutl snapshot restore "$WORK/snapshot.db" --data-dir "$WORK/etcd" --name verify \
	--initial-cluster "verify=$peer" --initial-advertise-peer-urls "$peer" >/dev/null ||
	fail restore "etcdutl did not restore $name"
rm -f "$WORK/snapshot.db"

echo "starting etcd on the restored $name, on $client, and waiting up to $START_BOUND seconds for it to answer healthy"
etcd --name verify --data-dir "$WORK/etcd" \
	--listen-client-urls "$client" --advertise-client-urls "$client" \
	--listen-peer-urls "$peer" --initial-advertise-peer-urls "$peer" \
	--initial-cluster "verify=$peer" >"$WORK/etcd.log" 2>&1 &
etcd_pid=$!
bound=$(($(date -u +%s) + START_BOUND))
until etcdctl --endpoints "$client" --command-timeout 5s endpoint health >/dev/null 2>&1; do
	if ! kill -0 "$etcd_pid" 2>/dev/null; then
		tail -n 5 "$WORK/etcd.log" >&2
		fail start "etcd exited on the restored $name"
	fi
	if [ "$(date -u +%s)" -ge "$bound" ]; then
		tail -n 5 "$WORK/etcd.log" >&2
		fail start "etcd on the restored $name did not answer healthy within $START_BOUND seconds"
	fi
	sleep 1
done

echo "reading $KEY from the restored $name"
found=$(etcdctl --endpoints "$client" --command-timeout 5s get "$KEY" --keys-only) ||
	fail key "etcd on the restored $name did not answer a read of $KEY"
printf '%s\n' "$found" | grep -Fqx "$KEY" || fail key "the restored $name holds no $KEY"

echo "ok: $name, taken $(((now - taken) / 60)) minutes ago, at revision $revision with $keys keys, restores and serves $KEY"
