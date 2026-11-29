"""The `etcd-snapshot` console script: an etcd snapshot taken out of the backup bucket for a recovery (`cli`).

The hourly snapshots are taken in the cluster, by the CronJob `etcd-snapshot`
(`components.backup.etcd`, cluster/storage.md §5), and their daily
restore-verify runs there too. What runs on a workstation is the other end:
`fetch` takes one snapshot out of the bucket, opens it, and checks it, so that
the restore runbook (operations.md §3.7) bootstraps etcd from a file already
known to restore, and compares the revision it prints with the one the
restored cluster reads.
"""
