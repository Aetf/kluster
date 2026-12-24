"""An application's scrape (`kluster.components.apps.metrics`): what it keeps, and what it refuses when built.

The job, the alerts and the readings here are the test's own, under names no
exporter and no reading of `kluster.lib.monitoring.readings` carries, so what
is held is how the declaration decides the scrape, never what the table
happens to hold. How each object of the scrape reads in the cluster -- the
scrape's endpoint, the policy's peer -- is the third parties' contract, which
the first application's `up` proves live and no case restates.
"""

from __future__ import annotations

import datetime as dt
import re

import pytest

from kluster.components.apps.metrics import Metrics, kept_names
from kluster.components.monitoring.rules import AlertRule
from kluster.conventions.alert import Citation, Tier
from kluster.lib.monitoring.readings import Reading, Resource

JOB = 'an-application'

#: The labels of the pods that serve the job's series.
PODS = {'app.kubernetes.io/name': JOB}

PORT = 9000


def _alert(name: str, expr: str) -> AlertRule:
    return AlertRule(
        alert=name,
        expr=expr,
        tier=Tier.ROUTINE,
        subject=None,
        title='应用有问题',
        meaning='应用出了问题。',
        first_step='看日志。',
        reading=None,
        playbook=Citation('docs/operations.md', '6.4'),
    )


def _reading(name: str, metric: str, job: str) -> Reading:
    return Reading(
        name=name,
        window=dt.timedelta(minutes=5),
        compute=lambda window: f'sum(rate({metric}{{job="{job}", cluster=""}}[{int(window.total_seconds())}s]))',
        unit='short',
        title=name,
        resource=Resource.CPU,
        per=(),
    )


ERRORS = _alert('ApplicationErrors', f'sum(increase(requests_total{{job="{JOB}", code=~"5.."}}[15m])) > 0')
QUEUED = _alert('ApplicationQueued', f'min_over_time(queue_length{{job="{JOB}"}}[30m]) > 0')


def test_the_scrape_keeps_every_name_its_alerts_select_and_drops_the_rest() -> None:
    keep = Metrics(JOB, PODS, PORT, (ERRORS, QUEUED)).keep

    assert re.fullmatch(keep, 'requests_total')
    assert re.fullmatch(keep, 'queue_length')
    assert not re.fullmatch(keep, 'requests_duration_seconds_bucket')
    assert not re.fullmatch(keep, 'queue_length_max')


def test_a_name_a_reading_selects_under_the_job_is_kept_beside_the_alerts() -> None:
    readings = (
        _reading('latency', 'requests_duration_seconds_bucket', JOB),
        _reading('elsewhere', 'other_seconds_total', 'another-job'),
    )

    assert kept_names(JOB, (ERRORS,), readings) == {'requests_total', 'requests_duration_seconds_bucket'}


@pytest.mark.parametrize(
    'alerts',
    [
        pytest.param((), id='nothing reads the scrape'),
        pytest.param(
            (ERRORS, _alert('Elsewhere', f'queue_length{{job=~"{JOB}|another-job"}} > 0')),
            id='an alert reads a job beside its own',
        ),
    ],
)
def test_a_scrape_nothing_reads_or_with_an_alert_on_a_job_beside_its_own_is_refused_when_built(
    alerts: tuple[AlertRule, ...],
) -> None:
    with pytest.raises(ValueError):
        _ = Metrics(JOB, PODS, PORT, alerts)
