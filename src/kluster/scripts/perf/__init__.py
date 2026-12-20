"""`perf`: the control planes' peaks the cluster cannot see of itself, recorded outside it and imported, and a wave's gate.

A from-scratch `up` installs the monitoring component partway through, and a
rebuild replaces a node a store's claim is bound on, so the first minutes of
every bring-up and rebuild, which carry the peak, reach no store in the cluster
(Aetf/kluster-ops#790 §4.5). The operator runs `perf record` around such a
run, and `perf import` once the history store is back:

-   `record` (`perf.record`) samples every control plane every few seconds
    through Talos, its pressure, disk statistics, load and memory, and etcd's
    metrics through the API server's node proxy once the API answers, into a
    file of Prometheus exposition, each series under the name and the `job`
    the cluster's own scrape gives it (`perf.procfs`, `perf.exposition`).
-   `import` (`perf.history`) writes that file into the history store where
    the store holds nothing of the same node and job, so a reading
    (`kluster.lib.monitoring.readings`) that takes every input from the file
    reads a recorded period as it reads a scraped one.

`gate` (`perf.gate`) judges a wave's window in the history store against
every reading's budgets, beside the previous soak's
(cluster/migration.md §0 rule 6), and exits non-zero where one was breached or
had no value on a control plane, but for a short gap in the history, which it
reads across.

How it reaches the cluster is `perf.cluster`; the command line is `perf.cli`.
operations.md §8.5 is when the recorder runs and what to check, and §8.6 how
the gate runs and what a wave's issue records of it.
"""
