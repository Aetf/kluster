"""The `backup-bucket` console script: an operator's act on the backup buckets from a workstation (`cli`).

What the cluster writes to the backup buckets it writes itself, each family
under its namespace's writer key. What runs on a workstation is an act the
cluster never takes: `hide` hides a claim's repository or a database's
archive by name, and `timeline` one timeline of such an archive, which
`archive` reads; `repository` lists the current and hidden snapshot versions
of a claim's restic repository. `rclone` is what such an act shares with any
workstation command over them: a scope's key out of `physical`'s state,
rclone's environment with it, and a run refused by B2's status.
"""
