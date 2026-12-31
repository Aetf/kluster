"""The monitoring stack's definitions that something beside its component reads, kept out of the component for that.

`kluster.components.monitoring` declares the monitoring stack. A script
imports no component (docs/style/pulumi.md, "Layering"), and an application
that declares a dashboard needs none of what declares the stack, so what
either reads as well as the component lives here:

-   `readings`: what the control planes and the workloads are measured by,
    each reading defined once, which the component's recording rules, SLO
    alerts and dashboard are made from.
-   `jobs`: the `job` label each scrape gives its series, which the readings
    and the rules select a series's source by, and the interval every job is
    scraped at.
-   `selectors`: which series a PromQL expression selects, which the rules'
    scrape-target family and `perf` both read off an expression.
-   `grafana`: what a dashboard names of the Grafana that shows it.
-   `vmsingle`: how the operator names a vmsingle's Deployment, Service and
    claim, and the port it serves one at, which the component's stores and a
    reader outside the program address a store by.

The names this repository chose, which the component declares under and a
reader outside the program reaches them by, are conventions
(`kluster.conventions.cluster`): the history store's name, etcd's metrics
port and the platform's namespaces. Nothing here declares a resource.
"""
