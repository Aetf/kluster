"""How the VictoriaMetrics operator and stack chart name and serve a vmsingle, and which vmsingle object each metrics store is: what a store's readers address it by."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from kluster import conventions

__all__ = (
    'METRICS_STORES',
    'STACK_CHART',
    'STACK_RELEASE',
    'VMSINGLE_PORT',
    'stack_fullname',
    'store_workload',
    'vmsingle_workload',
)

#: The port the operator serves a vmsingle's HTTP API at when its spec sets
#: no `port`.
VMSINGLE_PORT = 8428

#: The release the VictoriaMetrics stack chart is installed as: the name of
#: the monitoring component, which installs it under its own name.
STACK_RELEASE = 'monitoring'

#: The stack chart's name in its repository, the `<name>` of its pin's key.
STACK_CHART = 'victoria-metrics-k8s-stack'


def vmsingle_workload(vmsingle: str) -> str:
    """The name the operator gives a vmsingle object's Deployment, Service and claim: its `PrefixedName`."""
    return f'vmsingle-{vmsingle}'


def stack_fullname(release: str, chart: str) -> str:
    """The name the stack chart gives its objects at this release: `vm.fullname`, with no override set.

    victoria-metrics-common's `_helpers.tpl` L51-73 at stack chart 0.91.2: the
    release's name where it already holds the chart's, the two joined
    otherwise, cut to 63 characters with a trailing hyphen dropped. The
    recent store's vmsingle carries it.
    """
    fullname = release if chart in release else f'{release}-{chart}'
    return fullname[:63].removesuffix('-')


#: Each metrics store's vmsingle object, by the store's name, which is its
#: name in the bucket and the key of its backup in
#: `conventions.schedule.METRICS_BACKUPS`. A reader outside the program finds
#: the store by it. The recent store is the stack chart's own vmsingle,
#: installed as `STACK_RELEASE` from `STACK_CHART`; the history store is a
#: vmsingle the monitoring component declares beside it.
METRICS_STORES: Mapping[str, str] = MappingProxyType(
    {
        conventions.RECENT_STORE: stack_fullname(STACK_RELEASE, STACK_CHART),
        conventions.HISTORY_STORE: 'history',
    }
)


def store_workload(store: str) -> str:
    """The name of the Deployment, Service and claim of the metrics store `store`, by its name in `METRICS_STORES`."""
    return vmsingle_workload(METRICS_STORES[store])
