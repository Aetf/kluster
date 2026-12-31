"""What a dashboard names of the Grafana that shows it: the label it is found by, and the data source its log panels read.

The monitoring component runs Grafana and declares its data sources, and the
component whose readings a dashboard shows declares the dashboard
(declarative/workloads.md §1). The two meet in these names alone.
"""

from __future__ import annotations

__all__ = (
    'LOGS_DATASOURCE',
    'LOGS_DATASOURCE_TYPE',
    'SIDECAR_LABEL',
)

#: The label, and its value, the stack's dashboard sidecar collects a
#: `ConfigMap` by, in every namespace (`values.yaml`,
#: `grafana.sidecar.dashboards`, L2124-2125 at stack chart 0.91.2).
SIDECAR_LABEL = ('grafana_dashboard', '1')

#: The log store as Grafana's data source: its `uid`, which a panel names.
LOGS_DATASOURCE = 'logs'

#: Its type, which a panel names beside it: the identifier of the plugin that
#: reads the store (`docker/victorialogs-datasource.Containerfile`).
LOGS_DATASOURCE_TYPE = 'victoriametrics-logs-datasource'
