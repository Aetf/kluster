"""An application's own metrics: one call, `scraped`, declares their scrape together with what reads them.

**A scrape is declared with its readers.** A `Metrics` names the job, the
pods that serve the series, the metrics listener's port and the alerts that
read the series. What the scrape keeps is what reads it: every metric name
its alerts select, and every name a reading of `kluster.lib.monitoring.readings`
selects under its job (`kept_names`). A scrape that nothing reads would collect
what merely exists, so a `Metrics` whose alerts and readings select nothing
under its job is refused when it is built. So is an alert with a selector that
names no job, or a job beside its own: it would read a job that no
`ScrapeTargetDown` beside it watches, and go silent when that job stops.

`scraped` declares three objects in the application's namespace, so deleting
the component deletes all three:

-   **A `VMPodScrape`, named after the job**, of the pods' port named
    `PORT_NAME` at the `Metrics`' path. vmagent reads it where it stands
    (cluster-infra.md §1 item 6), at the interval it scrapes every job at, and
    the operator reads the pods of the object's own namespace where it names
    none (`getNamespacesFromNamespaceSelector`,
    `internal/controller/operator/factory/vmscrapes/vmscrapes.go` L232-243 at
    operator v0.74.0).
    -   **The job is stated** by a relabeling that writes `job`. The
        operator's default is the object's namespace and name, which the
        endpoint's own relabeling runs after (`podscrape.go` L150-153 and
        L175-177, in the same directory).
    -   **It keeps what its readers read**, by a `keep` on `__name__` over
        the metric names `kept_names` derives. vmagent relabels the scraped rows
        alone, and writes `up` and the `scrape_*` series it generates with no
        relabeling (`addAutoMetrics` and `addRow`,
        `lib/promscrape/scrapework.go` L1018-1044 and L1150-1151 at
        VictoriaMetrics v1.150.0), so `up` is read whatever the list holds.
-   **A `CiliumNetworkPolicy`, `<job>-scraper`, admitting the scraper**
    (`conventions.SCRAPER`) to the port over TCP, and nothing else. The
    namespace's default-deny admits only its own pods and the `ingress`
    entity (`kluster.lib.k8s.application_namespace`), so vmagent is refused
    until this exists. The peer is matched on its label and on its namespace, the
    label Cilium gives every endpoint for it
    ([`kubernetes.rst` L81-85](https://github.com/cilium/cilium/blob/v1.20.1/Documentation/security/policy/kubernetes.rst#L81-L85)),
    so a pod of another namespace carrying the same label gains nothing.
-   **A `VMRule`, named after the job**: one group, the alerts and then
    `target_down` of the job, which watches the job they read. `ScraperDown`
    is the monitoring component's, one alert for every job.

The port is a listener apart from the application's own, so admitting the
scraper to it admits it to nothing the application serves its users; a
component whose application offers none says why on record
(declarative/workloads.md §1). The one spelling of the port is the `Metrics`:
the pod's container takes it through `container_port`, which names it as
the scrape reads it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import AlertRule, RuleGroup, rule_group_spec, target_down
from kluster.lib.monitoring.readings import READINGS, Reading
from kluster.lib.monitoring.selectors import JOB_LABEL, selectors

__all__ = ('PORT_NAME', 'Metrics', 'kept_names', 'scraped')

#: The name of the container port the scrape reads.
PORT_NAME = 'metrics'


def kept_names(job: str, alerts: Sequence[AlertRule], readings: Sequence[Reading]) -> frozenset[str]:
    """The metric names a scrape of `job` keeps: each one a selector of an alert or a reading selects under the job."""
    exprs = (*(alert.expr for alert in alerts), *(reading.expr for reading in readings))
    return frozenset(
        selector.metric
        for expr in exprs
        for selector in selectors(expr)
        if selector.jobs is not None and job in selector.jobs
    )


@dataclass(frozen=True)
class Metrics:
    """An application's metrics, as a scrape reads them, with the alerts that read them.

    Refused when built: an alert with a selector that names no job, or a job
    beside `job`; and a scrape whose alerts and readings select nothing under
    `job`.
    """

    job: str
    """The `job` label every series carries, which every selector of each alert names."""
    pods: Mapping[str, str]
    """The labels of the pods that serve the series."""
    port: int
    """The metrics listener's port."""
    alerts: Sequence[AlertRule]
    path: str = '/metrics'

    def __post_init__(self) -> None:
        for alert in self.alerts:
            for selector in selectors(alert.expr):
                if selector.jobs != frozenset({self.job}):
                    raise ValueError(
                        f'{alert.alert} selects {selector.metric} under '
                        f'{"no job" if selector.jobs is None else sorted(selector.jobs)} rather than {self.job!r} '
                        'alone, so it reads a job no ScrapeTargetDown beside it watches'
                    )
        if not self.kept:
            raise ValueError(
                f'no alert and no reading selects a series under {self.job!r}, '
                'so its scrape would collect what nothing reads'
            )

    @property
    def kept(self) -> frozenset[str]:
        """The metric names the scrape keeps: what its alerts and the readings select under its job (`kept_names`)."""
        return kept_names(self.job, self.alerts, READINGS)

    @property
    def keep(self) -> str:
        """The regular expression the scrape keeps a series by, matched against its metric name in full."""
        return '|'.join(sorted(self.kept))

    def container_port(self) -> k8s.core.v1.ContainerPortArgs:
        """The metrics listener, as the container that serves it declares it: under the name the scrape reads."""
        return k8s.core.v1.ContainerPortArgs(name=PORT_NAME, container_port=self.port, protocol='TCP')


def scraped(
    resource_name: str,
    metrics: Metrics,
    *,
    namespace: pulumi.Input[str],
    opts: pulumi.ResourceOptions | None = None,
) -> None:
    """The scrape of an application's metrics, the policy admitting the scraper to them, and the rules that read them.

    :param resource_name: The logical name, which carries the declaring
        component's name.
    :param metrics: What is scraped, and the alerts that read it.
    :param namespace: The application's namespace, which every object is
        declared in.
    :param opts: Carries the Kubernetes provider the objects are declared
        through.
    """
    job = metrics.job
    _ = operator_object(
        f'{resource_name}-scrape',
        kind='VMPodScrape',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=job, namespace=namespace),
        spec={
            'selector': {'matchLabels': dict(metrics.pods)},
            'podMetricsEndpoints': [
                {
                    'port': PORT_NAME,
                    'path': metrics.path,
                    'relabelConfigs': [{'targetLabel': JOB_LABEL, 'replacement': job}],
                    'metricRelabelConfigs': [{'action': 'keep', 'sourceLabels': ['__name__'], 'regex': metrics.keep}],
                }
            ],
        },
        opts=opts,
    )
    scraper = conventions.SCRAPER
    _ = crds.cilium.v2.CiliumNetworkPolicy(
        f'{resource_name}-scraper',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=f'{job}-scraper', namespace=namespace),
        spec=crds.cilium.v2.CiliumNetworkPolicySpecArgs(
            description=f"Admit the scraper's pods to the metrics port of {job} alone.",
            endpoint_selector=crds.cilium.v2.CiliumNetworkPolicySpecEndpointSelectorArgs(
                match_labels=dict(metrics.pods)
            ),
            ingress=[
                crds.cilium.v2.CiliumNetworkPolicySpecIngressArgs(
                    from_endpoints=[
                        crds.cilium.v2.CiliumNetworkPolicySpecIngressFromEndpointsArgs(
                            match_labels={**scraper.labels, 'k8s:io.kubernetes.pod.namespace': scraper.namespace}
                        )
                    ],
                    to_ports=[
                        crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsArgs(
                            ports=[
                                crds.cilium.v2.CiliumNetworkPolicySpecIngressToPortsPortsArgs(
                                    port=str(metrics.port), protocol='TCP'
                                )
                            ]
                        )
                    ],
                )
            ],
        ),
        opts=opts,
    )
    _ = operator_object(
        f'{resource_name}-rules',
        kind='VMRule',
        metadata=k8s.meta.v1.ObjectMetaArgs(name=job, namespace=namespace),
        spec={'groups': [rule_group_spec(RuleGroup(job, (*metrics.alerts, target_down(job))))]},
        opts=opts,
    )
