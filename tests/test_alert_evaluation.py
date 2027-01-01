"""The cluster's alerting rules, evaluated by vmalert-tool over synthesized series.

`tests/test_monitoring.py` holds each rule to the fields it carries and to the
rows it is derived from; this module holds what each expression does. The
rule groups are the `VMRule` the `k8s-base` program declares against mocks,
and each one the `apps` program declares with an alert beside the
scheduled-job family's, written out as vmalert reads them, and
`vmalert-tool unittest` -- vmalert's rule engine, from the pinned `vmutils`
archive, which is held to the release the stack chart runs vmalert at --
evaluates each group over series the cases
synthesize, sampled at the scrape interval the component gives vmagent. A case
is evaluated with the rules it reads (`_evaluated`), at the interval the
component gives vmalert where a rule waits, and otherwise at the times it reads
(`_step`). A case about an age of days begins just ahead of it, with every time
in its series named from there (`_begun`), and one that has to wait out hours
is evaluated on a clock of its own (`COPY_CLOCK`, `_host_root`).

A check states which alerts of one name are firing at one time. Every alert it
expects carries the declared rule's labels and annotations, which vmalert-tool
compares whole and `tests/test_monitoring.py` holds; what a case holds is the
labels its expression keeps from the series, and the subject and the reading
as the rule's templates render them, written from the values of those labels
and of the series, with the summary the rendered subject and the rule's
title. Each label an alert keeps beyond its rule's own is one its subject
names (`rendered`), which holds every rule to the rule that an alert's labels
are its rule's own and the labels its subject names. Every rule of a group
fires in some check, and every alert name but the issue leg's check-in, which
fires always, is silent in some check.

Where a family is derived from rows, its cases are derived from the same rows:
a CronJob's series for each row of `conventions.schedule.SCHEDULED_JOBS` and
for a monthly job beside them (`MONTHLY`), a VolSync source and a database's
store for each retention class, and a target for each job the scrape-target
family watches, read off its declared rules. Times inside a case are the
row's own: its period, its deadline and its `max_age`.

The kubeconfig copy's rule is built from the date the program reads off the
copy in its configuration, so the program is declared here with a copy whose
client certificate expires `KUBECONFIG_ALERT_MARGIN` and a few minutes after
`T0` (`COPY_NOT_AFTER`), which puts the rule's threshold inside a case of
minutes at the intervals every other family runs at.

Series are written in vmalert-tool's notation, one value per step of the case's
interval: `_` is a step with no sample, `_xN` is N of them, `stale` is a
staleness marker, and `a+0xN` is `a` held for N steps after the first. A value
naming a time is offset by `T0`, where vmalert-tool's clock starts.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, cast

import apps_program
import k8s_base_installation
import pinned_tools
import process_sessions
import promql_parser
import pytest
import pytest_asyncio
import yaml
from client_kubeconfig import certificate_user, kubeconfig
from k8s_base_installation import Run, applied

import kluster.conventions.schedule as schedule
from kluster import conventions
from kluster.components.apps import authelia, exim, hath, runners
from kluster.components.apps.database import drill_job
from kluster.components.cilium import worker_gua_sync
from kluster.components.monitoring import (
    EVALUATION_INTERVAL,
    HEARTBEAT_GROUP_INTERVAL,
    backup_sizes,
    homelab_host,
    issues,
)
from kluster.components.monitoring.operator_objects import type_token
from kluster.components.monitoring.rules import (
    BACKUP_SIZE_GROUP,
    BACKUP_SYNC_TIME,
    BASE_BACKUP_STORE_CREATED,
    BASE_BACKUP_TIME,
    CERTIFICATE_NOT_READY_BOUND,
    CERTIFICATE_READY,
    CERTIFICATE_READY_TRANSITION_TIME,
    CERTIFICATE_RENEWAL_GRACE,
    CERTIFICATE_RENEWAL_TIME,
    CLAIM_FILES,
    CLAIM_UNREAD,
    CLASS_LABEL,
    CLOUD_NODES_UNREACHABLE,
    DRIVER_REQUESTS,
    HEARTBEAT,
    HOME_ONLINE_WINDOW,
    HOST_FAULT_WINDOW,
    HOST_MEMORY_WINDOW,
    ISSUE_LEG_CHECK_IN,
    ISSUE_LEG_REPEAT,
    ISSUE_LEG_WINDOW,
    KIND_LABEL,
    KUBECONFIG_COPY,
    MANY_RULES,
    MANY_RULES_FAILING,
    MANY_RULES_MINUTES,
    MANY_RULES_SPAN,
    NODE_BOOTED_WINDOW,
    NOTIFICATIONS_SETTLE,
    POOL_DATA_PERCENT,
    POOL_METADATA_PERCENT,
    POOL_READ_WINDOW,
    POOL_SIZE,
    RULE_EVALUATION_FAILING,
    RULE_FAILING_MINUTES,
    RULE_FAILING_SPAN,
    RUNNER_CREATED,
    RUNNER_PHASE_LABEL,
    SCRAPER_DOWN,
    SERVER_LABEL,
    WORKER_GUA_SYNC_GROUP,
    RuleGroup,
    chinese,
    named,
    rule_group_spec,
    scheduled_job_rules,
    target_down,
)
from kluster.conventions.alert import Tier
from kluster.conventions.schedule import ScheduledJob
from kluster.lib.monitoring import readings
from kluster.lib.monitoring.jobs import (
    APISERVER_JOB,
    CILIUM_AGENT_JOB,
    CILIUM_ENVOY_JOB,
    ETCD_JOB,
    KUBE_STATE_METRICS_JOB,
    KUBELET_JOB,
    LOG_AGENT_JOB,
    LOG_STORE_JOB,
    NODE_EXPORTER_JOB,
    SCRAPE_INTERVAL,
    SERIES_BRIDGE,
    TARGET_DOWN_PENDING,
    TOPOLVM_NODE_JOB,
)
from kluster.lib.monitoring.selectors import JOB_LABEL
from kluster.lib.versions import CHART
from kluster.scripts.update_crds import record, sources

VM_RULE = type_token('VMRule')

#: The tool, as `mise.toml` puts it on `PATH` from the `vmutils` archive.
VMALERT_TOOL = 'vmalert-tool'

#: The `mise.toml` pin of the `vmutils` archive, by the key mise's GitHub
#: backend names it under.
VMUTILS = 'github:VictoriaMetrics/VictoriaMetrics'

#: The stack chart's pin, whose recorded `appVersion` is the release vmalert runs at.
STACK_CHART = 'victoria-metrics-k8s-stack'

ROOT = Path(__file__).resolve().parents[1]

#: The bound of each `vmalert-tool` run, some tens of times the slowest
#: family's, the scrape targets', on a machine of the suite's own four workers.
#: What a run costs is the rules a case reads, times the length of its timeline
#: over its step, so a case about an age of days begins just ahead of it
#: (`_begun`) and one that has to wait out hours is evaluated on a coarser
#: clock (`COPY_CLOCK`, `_host_root`), rather than the bound raised. A
#: stop-loss, which nothing asserts on.
COMMAND_TIMEOUT = 300

#: The case bound, above the one run a case makes and the program's run under
#: mocks, which the first case on a worker sets up and which took up to 25 s
#: on the busy machine. A stop-loss, which nothing asserts on.
CASE_TIMEOUT = COMMAND_TIMEOUT + 120

#: The time vmalert-tool's clock starts at, 2000-01-01T00:00:00Z: `time()` at a
#: case's start, and the offset of every sample value that names a time.
T0 = 946684800

#: When the client certificate in the copy the program is declared with
#: expires: the alert's margin and ten minutes after `T0`, so the kubeconfig
#: copy's threshold lies ten minutes into its cases.
COPY_NOT_AFTER = dt.datetime.fromtimestamp(T0, dt.UTC) + conventions.KUBECONFIG_ALERT_MARGIN + dt.timedelta(minutes=10)

#: A staleness marker: the sample a scraper writes when a target leaves
#: service discovery, after which the series has no sample.
STALE = 'stale'

#: The scrape-target family's per-job alert, by name.
TARGET_DOWN = target_down('a-job').alert

#: The jobs whose targets on the cloud nodes say whether vmagent reaches them
#: (`CLOUD_NODES_UNREACHABLE`).
CLOUD_JOBS = (ETCD_JOB, KUBELET_JOB, NODE_EXPORTER_JOB)

#: The labels every series kube-state-metrics publishes carries beside its own.
KSM = {JOB_LABEL: KUBE_STATE_METRICS_JOB, 'instance': '10.0.0.1:8080'}

#: The target kube-state-metrics' series carry once it has moved to a new pod.
MOVED = {**KSM, 'instance': '10.0.0.2:8080'}

#: A restart of kube-state-metrics as vmagent records it, about as long as one
#: takes on the cluster: a scrape that fails writes a stale marker on every
#: series the last one held, and no series has a sample again until it serves,
#: this long after.
RESTART = dt.timedelta(minutes=2)

SECOND = dt.timedelta(seconds=1)

#: How far to either side of a threshold a check looks: past an evaluation
#: interval and a scrape interval both, so a check never lands on the step at
#: which an alert changes.
MARGIN = dt.timedelta(minutes=1)

type Point = float | Literal['stale'] | None
type Labels = Mapping[str, str]
type Rule = Mapping[str, Any]


def _minutes(minutes: float) -> dt.timedelta:
    return dt.timedelta(minutes=minutes)


def _pending(rule: Rule) -> dt.timedelta:
    """A declared rule's `for`, which the program writes as one count of one unit (`conventions.backup.duration`).

    Zero where the rule declares none.
    """
    if 'for' not in rule:
        return dt.timedelta(0)
    text: str = rule['for']
    return dict(conventions.DURATION_UNITS)[text[-1]] * int(text[:-1])


def _equalities(expr: str) -> frozenset[tuple[str, str]]:
    """Every `label="value"` matcher of every selector in a PromQL expression."""
    found: set[tuple[str, str]] = set()

    def visit(node: promql_parser.Expr) -> bool:
        if isinstance(node, promql_parser.VectorSelector):
            found.update(
                (matcher.name, matcher.value)
                for matcher in node.matchers.matchers
                if matcher.op == promql_parser.MatchOp.Equal
            )
        return True

    _ = promql_parser.walk(promql_parser.parse(expr), pre_visit=visit)
    return frozenset(found)


@dataclass(frozen=True)
class Group:
    """One rule group as the program declares it."""

    name: str
    rules: Sequence[Rule]

    def rule(self, alert: str, **selected: str) -> Rule:
        """The one declared alert named `alert` that carries or selects each label of `selected` at its value."""
        found = [
            rule
            for rule in self.rules
            if rule.get('alert') == alert
            and set(selected.items()) <= set(rule['labels'].items()) | _equalities(rule['expr'])
        ]
        assert len(found) == 1, f'{self.name} declares {len(found)} rules named {alert} with {selected}'
        return found[0]

    def record(self, name: str) -> str:
        """The series the one declared recording rule whose record is named `name` writes, under any window."""
        found = [rule['record'] for rule in self.rules if 'record' in rule and rule['record'].split(':')[1] == name]
        assert len(found) == 1, f'{self.name} declares {len(found)} records named {name}'
        return found[0]

    @property
    def alerts(self) -> frozenset[str]:
        return frozenset(rule['alert'] for rule in self.rules if 'alert' in rule)

    @property
    def records(self) -> frozenset[str]:
        return frozenset(rule['record'] for rule in self.rules if 'record' in rule)


@dataclass(frozen=True)
class Alert:
    """An alert a check expects firing: the declared rule that raises it, the labels it keeps from the series, and what its templates render.

    `subject` and `reading` are the rendered text, written from the values
    of the labels kept and of the series; `None` is the rule's own, which a
    rule whose field reads nothing renders unchanged, or a rule that has none
    does not carry. `count` stands for
    `reading` where the rule's reading is a count alone (`COUNT`): the value
    it renders.
    """

    rule: Rule
    kept: Labels = field(default_factory=dict[str, str])
    subject: str | None = None
    reading: str | None = None
    count: float | None = None


@dataclass(frozen=True)
class Check:
    """Every alert named `alert` that is firing at `at`; none at all where `firing` is empty."""

    at: dt.timedelta
    alert: str
    firing: Sequence[Alert] = ()


@dataclass(frozen=True)
class Sample:
    """The series a recording rule writes, at `at`: one value per label set, and none at all where `values` is empty."""

    at: dt.timedelta
    record: str
    values: Sequence[tuple[Labels, float]] = ()


@dataclass(frozen=True)
class Alone:
    """At `at`, the alerts of exactly one of the names `alerts` are firing, whichever it is."""

    at: dt.timedelta
    alerts: Sequence[str]

    @property
    def expr(self) -> str:
        """How many of the names have an alert firing, off the series vmalert writes of its alerts."""
        return f'count(count by (alertname) (ALERTS{{alertname=~"{"|".join(self.alerts)}", alertstate="firing"}}))'


@dataclass(frozen=True)
class Series:
    """One input series: its metric, its labels and its values in vmalert-tool's notation."""

    metric: str
    labels: Labels
    values: str


@dataclass(frozen=True)
class Case:
    """A set of series and what the group's alerts do over them."""

    name: str
    series: Sequence[Series]
    checks: Sequence[Check] = ()
    interval: dt.timedelta = SCRAPE_INTERVAL
    samples: Sequence[Sample] = ()
    alone: Sequence[Alone] = ()
    evaluation: dt.timedelta = EVALUATION_INTERVAL
    """How often the case's rules are evaluated where one of them carries state from one evaluation to the next (`_step`)."""
    among: Sequence[Rule] | None = None
    """The rules its checks are read among, where they are not every rule of the names it reads: some of a family
    of one template's rules, where another case holds the rest."""


def _number(value: float) -> str:
    return str(int(value)) if value == int(value) else repr(value)


def values(points: Mapping[dt.timedelta, Point], until: dt.timedelta, interval: dt.timedelta) -> str:
    """A series' values from `points`: each held from its time until the next, none before the first.

    A `None` point ends the series there, with no marker; a `STALE` point
    writes one marker at its step and leaves the series with no sample after it.
    """
    at: dict[int, Point] = {}
    for time, point in points.items():
        assert time % interval == dt.timedelta(0), f'{time} is not a step of {interval}'
        at[time // interval] = point
    runs: list[tuple[Point, int]] = []
    current: Point = None
    for step in range(until // interval + 1):
        current = at.get(step, current)
        if runs and runs[-1][0] == current and current != STALE:
            runs[-1] = (current, runs[-1][1] + 1)
        else:
            runs.append((current, 1))
        if current == STALE:
            current = None
    words: list[str] = []
    for point, count in runs:
        if point is None:
            words.append('_' if count == 1 else f'_x{count}')
        elif point == STALE:
            words.append(STALE)
        else:
            words.append(f'{_number(point)}+0x{count - 1}')
    return ' '.join(words)


def counter(
    metric: str,
    labels: Labels,
    slopes: Mapping[dt.timedelta, float],
    until: dt.timedelta,
    interval: dt.timedelta = SCRAPE_INTERVAL,
) -> Series:
    """A counter that starts at 0 with the case and grows by each slope a step from its time on, 0 before the first."""
    words: list[str] = []
    value = 0.0
    slope = 0.0
    run: tuple[float, float, int] | None = None
    for step in range(until // interval + 1):
        at = interval * step
        slope = slopes.get(at, slope)
        if step:
            value += slope
        if run is not None and run[1] == slope:
            run = (run[0], slope, run[2] + 1)
            continue
        if run is not None:
            words.append(f'{_number(run[0])}+{_number(run[1])}x{run[2] - 1}')
        run = (value, slope, 1)
    assert run is not None
    words.append(f'{_number(run[0])}+{_number(run[1])}x{run[2] - 1}')
    return Series(metric, labels, ' '.join(words))


def series(
    metric: str,
    labels: Labels,
    points: Mapping[dt.timedelta, Point],
    until: dt.timedelta,
    interval: dt.timedelta = SCRAPE_INTERVAL,
) -> Series:
    return Series(metric, labels, values(points, until, interval))


def timestamp(at: dt.timedelta) -> float:
    """A sample value naming the time `at` after the case's start."""
    return T0 + at.total_seconds()


def _begun(points: Mapping[dt.timedelta, Point], begins: dt.timedelta) -> dict[dt.timedelta, Point]:
    """`points` as a case that begins at `begins` holds them: from its start, the last one at or ahead of it.

    So a case about an age of days runs for the minutes around it. A point
    that names a time names it before the start (`timestamp`).
    """
    return {max(at - begins, dt.timedelta(0)): points[at] for at in sorted(points)}


def rendered(alert: Alert) -> dict[str, str]:
    """The annotations an alert carries: the rule's, with its subject, summary and reading as the case renders them.

    The summary is the rendered subject and the rule's title after it, or the
    title alone for a rule with no subject. The labels the alert keeps beyond its rule's own are each one its subject
    names (`rules.named`), so the summary names every label that tells it
    from another alert of its rule.
    """
    annotations: dict[str, str] = dict(alert.rule['annotations'])
    declared = annotations.get('subject')
    unnamed = set(alert.kept) - set(alert.rule['labels']) - named(declared)
    assert not unnamed, f'{alert.rule["alert"]} keeps {sorted(unnamed)}, which its subject {declared!r} does not name'
    if alert.subject is not None:
        assert declared is not None, f'{alert.rule["alert"]} has no subject to render'
        annotations['subject'] = alert.subject
        annotations['summary'] = alert.subject + annotations['summary'].removeprefix(declared)
    if alert.reading is not None:
        assert 'reading' in annotations, f'{alert.rule["alert"]} has no reading to render'
        annotations['reading'] = alert.reading
    if alert.count is not None:
        assert alert.reading is None, f'{alert.rule["alert"]}: a reading given both as text and as a count'
        declared_reading = annotations.get('reading', '')
        assert declared_reading.count('{{') == declared_reading.count(COUNT) == 1, (
            f'{alert.rule["alert"]}: {declared_reading!r} is no count alone'
        )
        annotations['reading'] = declared_reading.replace(COUNT, _counted(alert.count))
    return annotations


#: A reading's count: the alert's value, as vmalert's `humanize` writes it.
COUNT = '{{ $value | humanize }}'


def _counted(value: float) -> str:
    """A count as `humanize` writes it: below a thousand, to four significant digits, which a whole count is as it is (`humanize`, `app/vmalert/templates/template.go` L282 at VictoriaMetrics v1.150.0)."""
    assert 1 <= value < 1000, f'{value} is outside the counts these cases write'
    return _number(value)


def humanized(length: dt.timedelta) -> str:
    """A length as vmalert's `humanizeDuration` writes it: days, hours, minutes and whole seconds, from the largest that is not 0, or seconds to four significant digits under a minute.

    Prometheus's template function, which vmalert's templates carry
    (`humanizeDuration`, `app/vmalert/templates/template.go` L325 at
    VictoriaMetrics v1.150.0). Lengths under a second do not occur in these cases.
    """
    seconds = length.total_seconds()
    assert seconds >= 1, f'{length} is under a second'
    whole = int(seconds)
    days, hours, minutes = whole // 86400, whole // 3600 % 24, whole // 60 % 60
    if days:
        return f'{days}d {hours}h {minutes}m {whole % 60}s'
    if hours:
        return f'{hours}h {minutes}m {whole % 60}s'
    if minutes:
        return f'{minutes}m {whole % 60}s'
    return f'{seconds:.4g}s'


def _evaluated(case: Case, group: Group) -> list[Rule]:
    """The group's rules a case is evaluated with: those of the names it reads, and the records they read.

    A check states every alert of its name, so a rule of another name moves no
    verdict of the case, and evaluating it at every step is time alone.
    """
    names = {check.alert for check in case.checks} | {one.record for one in case.samples}
    names |= {alert for one in case.alone for alert in one.alerts}
    among = group.rules if case.among is None else case.among
    read = [rule for rule in among if _name(rule) in names]
    assert names <= {_name(rule) for rule in read}, f'{case.name}: reads {sorted(names)}, of which some are no rule'
    while grown := [
        rule
        for rule in group.rules
        if 'record' in rule and rule not in read and any(rule['record'] in one['expr'] for one in read)
    ]:
        read += grown
    return [rule for rule in group.rules if rule in read]


def _name(rule: Rule) -> str:
    return rule['alert'] if 'alert' in rule else rule['record']


def _step(case: Case, rules: Sequence[Rule]) -> dt.timedelta:
    """How often `rules` are evaluated over the case: at the times it reads, unless one of them carries state between.

    An alert with no `for`, over the scraped series alone, fires by what they
    hold at one evaluation, whatever the evaluations before it found. So its
    rules are evaluated on the coarsest step every time read falls on. A rule
    that waits, or that reads what a rule wrote, takes the case's own interval.
    """
    if any({'for', 'keep_firing_for'} & set(rule) or _reads_rules(rule, rules) for rule in rules):
        return case.evaluation
    times = [one.at for one in (*case.checks, *case.samples, *case.alone)]
    return SECOND * math.gcd(*(time // SECOND for time in times)) or case.evaluation


def _reads_rules(rule: Rule, rules: Sequence[Rule]) -> bool:
    return 'ALERTS' in rule['expr'] or any(one['record'] in rule['expr'] for one in rules if 'record' in one)


def _test(case: Case, group: str) -> dict[str, object]:
    """One case as vmalert-tool's test file spells it."""

    def labels(selector: Series) -> str:
        return ', '.join(f'{name}="{value}"' for name, value in selector.labels.items())

    def expected(check: Check, alert: Alert) -> dict[str, object]:
        assert alert.rule['alert'] == check.alert, f'{case.name}: a {alert.rule["alert"]} under {check.alert}'
        return {
            'exp_labels': {**alert.kept, **alert.rule['labels'], 'alertname': check.alert, 'alertgroup': group},
            'exp_annotations': rendered(alert),
        }

    def sample(record: str, at: Labels, value: float) -> dict[str, object]:
        spelled = ', '.join(f'{name}="{label}"' for name, label in at.items())
        return {'labels': f'{record}{{{spelled}}}', 'value': value}

    return {
        'name': case.name,
        'interval': conventions.duration(case.interval),
        'input_series': [{'series': f'{one.metric}{{{labels(one)}}}', 'values': one.values} for one in case.series],
        'metricsql_expr_test': [
            {
                'expr': one.record,
                'eval_time': conventions.duration(one.at),
                'exp_samples': [sample(one.record, at, value) for at, value in one.values],
            }
            for one in case.samples
        ]
        + [
            {
                'expr': one.expr,
                'eval_time': conventions.duration(one.at),
                'exp_samples': [{'labels': '{}', 'value': 1}],
            }
            for one in case.alone
        ],
        'alert_rule_test': [
            {
                'eval_time': conventions.duration(check.at),
                'groupname': group,
                'alertname': check.alert,
                'exp_alerts': [expected(check, alert) for alert in check.firing],
            }
            for check in case.checks
        ],
    }


# -- alert-channel ------------------------------------------------------------------


#: The issue receiver's count of its writes, and its labels as its scrape writes them.
ISSUE_WRITES = 'github_api_requests_total'
ISSUE_WRITES_LABELS = {JOB_LABEL: issues.JOB, 'instance': '10.0.0.5:8080', 'api': 'issues', 'status': '200'}


def _writes(at: Sequence[dt.timedelta], start: dt.timedelta = dt.timedelta(0)) -> dict[dt.timedelta, Point]:
    """A count of writes: 0 from `start`, and rising by one at each of `at`."""
    return {start: 0, **{time: count for count, time in enumerate(at, start=1)}}


def alert_channel(group: Group) -> Iterator[Case]:
    """Alertmanager's failed deliveries, inside the rule's window and after it, with the home on the internet and around its outages, and the two check-ins.

    A failing integration is one alert whatever reports it: a restart of
    alertmanager leaves its count under a new `instance`, beside the old. The
    rule holds back for `NOTIFICATIONS_SETTLE` after a scrape that no cloud
    node answered, and reads the time before a case's first sample as one, so
    a delivery whose failure is to be told fails later than that into its case.
    The issue leg's check-in fires always. The cluster's fires while the
    issue receiver's count of its writes rose within `ISSUE_LEG_WINDOW`, one
    write an `ISSUE_LEG_REPEAT` as the issue leg's check-in makes them: it
    stops a window after the last write, fires again at the next, and reads
    the count across a restart of the receiver as one.
    """
    failing = group.rule('AlertNotificationsFailing')
    check_in = Alert(group.rule(HEARTBEAT.alert))
    issue_leg = Alert(group.rule(ISSUE_LEG_CHECK_IN.alert))
    metric = 'alertmanager_notifications_failed_total'
    integration = {'integration': 'webhook', 'reason': 'clientError'}
    labels = {**integration, JOB_LABEL: 'vmalertmanager', 'instance': '10.0.0.3:9093'}

    def failed(count: int) -> Alert:
        subject = f'{integration["integration"]}（{integration["reason"]}）'
        return Alert(failing, integration, subject, count=count)

    start = dt.timedelta(0)

    def cloud(points: Mapping[dt.timedelta, Point], until: dt.timedelta) -> list[Series]:
        return [
            series('up', {JOB_LABEL: job, 'instance': f'{node}:{job}', 'node': node}, points, until)
            for node in conventions.CLOUD_NODES
            for job in CLOUD_JOBS
        ]

    def silent(until: dt.timedelta) -> list[Check]:
        return [Check(_minutes(m), failing['alert']) for m in range(until // _minutes(1))]

    fails = NOTIFICATIONS_SETTLE + _minutes(5)
    window = _minutes(15)
    until = fails + window + _minutes(5)
    yield Case(
        'no delivery fails',
        [*cloud({start: 1}, until), series(metric, labels, {start: 0}, until)],
        [Check(fails, failing['alert']), Check(fails, ISSUE_LEG_CHECK_IN.alert, [issue_leg])],
    )
    yield Case(
        'a delivery fails while the cloud nodes answer, and the issue receiver writes nothing',
        [
            *cloud({start: 1}, until),
            series(metric, labels, {start: 0, fails: 1}, until),
            series(ISSUE_WRITES, ISSUE_WRITES_LABELS, {start: 1}, until),
        ],
        [
            Check(fails - MARGIN, failing['alert']),
            Check(fails + MARGIN, failing['alert'], [failed(1)]),
            Check(fails + window - MARGIN, failing['alert'], [failed(1)]),
            Check(fails + window + MARGIN, failing['alert']),
        ],
    )
    restarted = {**labels, 'instance': '10.0.0.4:9093'}
    yield Case(
        'a delivery fails before alertmanager restarts and after',
        [
            *cloud({start: 1}, until),
            series(metric, labels, {start: 0, fails: 1}, until),
            series(metric, restarted, {start: 0, fails: 1}, until),
        ],
        [Check(fails + MARGIN, failing['alert'], [failed(2)])],
    )
    # A post that cannot be written fails a minute after it began, the
    # check-in's group interval, and once a minute from then on. The last ones
    # fail once the cloud nodes answer again.
    settled = NOTIFICATIONS_SETTLE + _minutes(5)
    lag = _minutes(4)
    a_minute = SCRAPE_INTERVAL / _minutes(1)

    for length in (_minutes(2), _minutes(60)):
        until = settled + length + 2 * NOTIFICATIONS_SETTLE
        writes = [ISSUE_LEG_REPEAT * step for step in range(1, until // ISSUE_LEG_REPEAT)]
        yield Case(
            f'the whole home is offline for {conventions.duration(length)}',
            [
                *cloud({start: 1, settled: 0, settled + length: 1}, until),
                counter(
                    metric,
                    labels,
                    {settled + HEARTBEAT_GROUP_INTERVAL: a_minute, settled + length + lag: 0},
                    until,
                ),
                series(
                    ISSUE_WRITES,
                    ISSUE_WRITES_LABELS,
                    _writes([at for at in writes if not settled <= at < settled + length + lag]),
                    until,
                ),
            ],
            silent(until),
        )
    back = settled + _minutes(60)
    told = back + NOTIFICATIONS_SETTLE
    until = told + _minutes(20)
    yield Case(
        'a leg breaks while the whole home is offline, and stays broken',
        [
            *cloud({start: 1, settled: 0, back: 1}, until),
            counter(metric, labels, {settled + HEARTBEAT_GROUP_INTERVAL: a_minute}, until),
        ],
        [
            *silent(told),
            Check(told + MARGIN, failing['alert'], [failed(15)]),
            Check(until - MARGIN, failing['alert'], [failed(15)]),
        ],
    )
    leg = ISSUE_LEG_WINDOW
    long = 4 * leg
    every = [ISSUE_LEG_REPEAT * step for step in range(1, long // ISSUE_LEG_REPEAT + 1)]
    yield Case(
        'the issue leg writes at every check-in',
        [series(ISSUE_WRITES, ISSUE_WRITES_LABELS, _writes(every), long)],
        [Check(time, HEARTBEAT.alert, [check_in]) for time in (ISSUE_LEG_REPEAT + MARGIN, leg, 2 * leg, long - MARGIN)],
    )
    last = leg
    resumes = last + 2 * leg
    yield Case(
        'the issue leg stops writing, and writes again',
        [series(ISSUE_WRITES, ISSUE_WRITES_LABELS, _writes([t for t in every if t <= last or t >= resumes]), long)],
        [
            Check(last + leg - MARGIN, HEARTBEAT.alert, [check_in]),
            Check(last + leg + MARGIN, HEARTBEAT.alert),
            Check(resumes - MARGIN, HEARTBEAT.alert),
            Check(resumes + MARGIN, HEARTBEAT.alert, [check_in]),
        ],
    )
    restarts = last + ISSUE_LEG_REPEAT // 2
    moved = {**ISSUE_WRITES_LABELS, 'instance': '10.0.0.6:8080'}
    yield Case(
        'the issue receiver restarts, its count starting over under a new instance',
        [
            series(
                ISSUE_WRITES, ISSUE_WRITES_LABELS, {**_writes([t for t in every if t <= last]), restarts: STALE}, long
            ),
            series(ISSUE_WRITES, moved, _writes([t for t in every if t > restarts], restarts), long),
        ],
        [
            Check(time, HEARTBEAT.alert, [check_in])
            for time in (restarts - MARGIN, restarts + MARGIN, 2 * leg, long - MARGIN)
        ],
    )
    unread = last + leg + ISSUE_LEG_REPEAT
    read_again = unread + leg + ISSUE_LEG_REPEAT
    written = read_again + ISSUE_LEG_REPEAT
    end = written + ISSUE_LEG_REPEAT
    receiver = {key: ISSUE_WRITES_LABELS[key] for key in (JOB_LABEL, 'instance')}
    yield Case(
        'the issue leg stops writing before the scrapes of the receiver fail for a while, and writes again after',
        [
            series('up', receiver, {dt.timedelta(0): 1, unread: 0, read_again: 1}, end),
            series(
                ISSUE_WRITES,
                ISSUE_WRITES_LABELS,
                {
                    **_writes([t for t in every if t <= last]),
                    unread: STALE,
                    read_again: last // ISSUE_LEG_REPEAT,
                    written: last // ISSUE_LEG_REPEAT + 1,
                },
                end,
            ),
        ],
        [
            Check(read_again + MARGIN, HEARTBEAT.alert),
            Check(written - MARGIN, HEARTBEAT.alert),
            Check(written + MARGIN, HEARTBEAT.alert, [check_in]),
        ],
    )
    yield Case(
        'no series at all',
        [],
        [Check(dt.timedelta(0), HEARTBEAT.alert), Check(dt.timedelta(0), ISSUE_LEG_CHECK_IN.alert, [issue_leg])],
    )


# -- nodes --------------------------------------------------------------------------


def _node(
    node: str,
    ready: Mapping[dt.timedelta, bool],
    until: dt.timedelta,
    publisher: Labels = KSM,
    stops: dt.timedelta | None = None,
) -> list[Series]:
    """kube-state-metrics' Ready condition of `node`, one series per status, each 1 where it holds, as `publisher` scrapes it.

    Where `stops` is given, each series gets a stale marker there and no sample after it.
    """
    statuses: dict[str, dict[dt.timedelta, Point]] = {
        'true': {time: float(state) for time, state in ready.items()},
        'false': {time: float(not state) for time, state in ready.items()},
        'unknown': dict.fromkeys(ready, 0.0),
    }
    if stops is not None:
        for points in statuses.values():
            points[stops] = STALE
    return [
        series(
            'kube_node_status_condition',
            {'node': node, 'condition': 'Ready', 'status': status, **publisher},
            points,
            until,
        )
        for status, points in statuses.items()
    ]


def nodes(group: Group) -> Iterator[Case]:
    """A node that stops being ready, for longer than the rule's pending and for less, and for two scrapes.

    The two-scrape case is timed by the program's scrape and evaluation
    intervals rather than by the rule, so it holds the floor of whatever `for`
    the rule declares. A node is one alert whatever reports it: a restart of
    kube-state-metrics leaves its series under a new `instance`, beside the
    old, and the alert carries the node alone. A restart of it inside the
    hold delays the alert by nothing, and one while the alert fires leaves it
    firing through the gap in its series.
    """
    rule = group.rule('NodeNotReady')
    not_ready = Alert(rule, {'node': 'node-a'}, 'node-a')
    pending = _pending(rule)
    until = _minutes(40)
    start = dt.timedelta(0)
    ready = _node('node-b', {start: True}, until)
    yield Case(
        'every node ready', [*_node('node-a', {start: True}, until), *ready], [Check(_minutes(30), rule['alert'])]
    )
    down = _minutes(5)
    yield Case(
        'a node stops being ready',
        [*_node('node-a', {start: True, down: False}, until), *ready],
        [
            Check(down + pending - MARGIN, rule['alert']),
            Check(
                down + pending + MARGIN,
                rule['alert'],
                [not_ready],
            ),
        ],
    )
    yield Case(
        'a node not ready as two kube-state-metrics pods report it',
        [
            *_node('node-a', {start: True, down: False}, until),
            *_node('node-a', {start: True, down: False}, until, MOVED),
            *ready,
        ],
        [Check(down + pending + MARGIN, rule['alert'], [not_ready])],
    )
    yield Case(
        'a node not ready for less than the pending',
        [*_node('node-a', {start: True, down: False, down + pending - MARGIN: True}, until), *ready],
        [Check(down + pending - 2 * MARGIN, rule['alert']), Check(down + pending + MARGIN, rule['alert'])],
    )
    inside = down + pending / 2
    firing = down + pending + 2 * MARGIN
    again = {**KSM, 'instance': '10.0.0.3:8080'}
    yield Case(
        'kube-state-metrics moves to a new pod inside the hold of a node not ready, and again while it fires',
        [
            *_node('node-a', {start: True, down: False}, until, stops=inside),
            *_node('node-a', {inside + RESTART: False}, until, MOVED, stops=firing),
            *_node('node-a', {firing + RESTART: False}, until, again),
        ],
        [
            Check(down + pending - MARGIN, rule['alert']),
            Check(down + pending + MARGIN, rule['alert'], [not_ready]),
            *(
                Check(firing + EVALUATION_INTERVAL * k, rule['alert'], [not_ready])
                for k in range((RESTART + 2 * SCRAPE_INTERVAL) // EVALUATION_INTERVAL + 1)
            ),
        ],
    )
    # A Ready status wrong for two scrapes is read for at most two scrapes and
    # an evaluation, which no `for` worth declaring fires inside.
    blip = 2 * SCRAPE_INTERVAL
    yield Case(
        'a node not ready for two scrapes',
        [*_node('node-a', {start: True, down: False, down + blip: True}, until), *ready],
        [
            Check(down + EVALUATION_INTERVAL * k, rule['alert'])
            for k in range((blip + EVALUATION_INTERVAL) // EVALUATION_INTERVAL + 1)
        ],
    )
    yield from _boots(group)
    yield from _gpu(group)


def _boot_times(
    node: str, boots: Mapping[dt.timedelta, dt.timedelta | Literal['stale'] | None], until: dt.timedelta, **target: str
) -> Series:
    """The boot time the node exporter on `node` publishes: from each time on, the time it names, or a gap."""
    points: dict[dt.timedelta, Point] = {
        at: timestamp(boot) if isinstance(boot, dt.timedelta) else boot for at, boot in boots.items()
    }
    return series('node_boot_time_seconds', {**_exporter(node), **target}, points, until)


def _boots(group: Group) -> Iterator[Case]:
    """A node's boot raises one alert, which a gap in its series and a correction of its clock neither end nor raise again.

    A node that keeps booting inside the window keeps the one alert firing,
    with the last boot's time as its reading, and so does a node whose machine
    is made again under its name. A boot after the window is a firing of its
    own, the alert having ended before it. A node seen for the first time raises it as
    any other boot does. A node that has run for longer than the window raises
    nothing, whatever its series or its clock does.
    """
    rule = group.rule('NodeBooted')
    window = NODE_BOOTED_WINDOW
    start = dt.timedelta(0)
    up = -dt.timedelta(days=30)
    until = 3 * window

    def booted(node: str, boot: dt.timedelta) -> Alert:
        at = dt.datetime.fromtimestamp(timestamp(boot), dt.UTC)
        return Alert(rule, {'node': node}, node, f'{at:%Y-%m-%d %H:%M:%S} +0000 UTC 启动')

    def quiet(*at: dt.timedelta) -> list[Check]:
        return [Check(time, rule['alert']) for time in at]

    def steady(since: dt.timedelta, end: dt.timedelta, *alerts: Alert) -> list[Check]:
        """The same alerts at every evaluation from `since` to `end`."""
        steps = (end - since) // EVALUATION_INTERVAL
        return [Check(since + EVALUATION_INTERVAL * k, rule['alert'], alerts) for k in range(steps + 1)]

    down, boot, back = _minutes(10), _minutes(11), _minutes(13)
    joined = back + window / 2
    yield Case(
        'a node reboots, another joins, and a third stays up',
        [
            _boot_times('node-a', {start: up, down: STALE, back: boot}, until),
            _boot_times('node-b', {joined: joined - MARGIN}, until),
            _boot_times('node-c', {start: up}, until),
        ],
        [
            *quiet(down - MARGIN, back - MARGIN),
            Check(back + MARGIN, rule['alert'], [booted('node-a', boot)]),
            Check(joined + MARGIN, rule['alert'], [booted('node-a', boot), booted('node-b', joined - MARGIN)]),
            Check(boot + window + MARGIN, rule['alert'], [booted('node-b', joined - MARGIN)]),
            *quiet(joined + window),
        ],
    )
    second = boot + 2 * window
    yield Case(
        'a node boots a second time after the first firing ended',
        [
            _boot_times(
                'node-a',
                {start: up, down: STALE, back: boot, second - MARGIN: STALE, second + MARGIN: second},
                2 * until,
            )
        ],
        [
            *steady(back + MARGIN, boot + window - MARGIN, booted('node-a', boot)),
            *steady(boot + window + MARGIN, second),
            *steady(second + 2 * MARGIN, second + window - MARGIN, booted('node-a', second)),
            *quiet(second + window + MARGIN),
        ],
    )
    # The exporter's restart ends its series with a marker, and vmagent's stop
    # with none. Each node is scraped a last time, or not at all for a while,
    # for longer than a query reads a series back over.
    exporter, gone = back + _minutes(1), back + _minutes(4)
    yield Case(
        'the node exporter restarts and then the node goes down, and vmagent is away, inside the window of a boot',
        [
            _boot_times(
                'node-a',
                {
                    start: up,
                    down: STALE,
                    back: boot,
                    exporter: STALE,
                    exporter + RESTART: boot,
                    gone: STALE,
                },
                until,
            ),
            _boot_times(
                'node-b', {start: up, down: STALE, back: boot, exporter: None, exporter + _minutes(10): boot}, until
            ),
        ],
        [
            *steady(back + MARGIN, boot + window - MARGIN, booted('node-a', boot), booted('node-b', boot)),
            *quiet(boot + window + MARGIN, until - MARGIN),
        ],
    )
    gap = _minutes(10)
    yield Case(
        'nodes long up are not scraped for a while, and the clock of one is set forward by hours meanwhile',
        [
            _boot_times('node-a', {start: up, gap: STALE, 2 * gap: up}, until),
            _boot_times('node-b', {start: up, gap: None, 2 * gap: up + 5 * window}, until),
        ],
        quiet(*(gap / 2 * k for k in range(1, 9))),
    )
    corrected = back + _minutes(5)
    ahead, behind = boot + _minutes(5), boot - _minutes(5)
    yield Case(
        "a node's clock is ahead at its boot and is set back after its first scrapes, and another's is behind",
        [
            _boot_times('node-a', {start: up, down: STALE, back: ahead, corrected: boot}, until),
            _boot_times('node-b', {start: up, down: STALE, back: behind, corrected: boot}, until),
        ],
        [
            *steady(back + MARGIN, corrected - MARGIN, booted('node-a', ahead), booted('node-b', behind)),
            *steady(corrected + MARGIN, boot + window - MARGIN, booted('node-a', boot), booted('node-b', boot)),
            *quiet(boot + window + MARGIN, until - MARGIN),
        ],
    )
    # Each boot follows the one before by less than the window. The old series
    # is read until the first scrape of the new boot, two minutes later.
    every = window * 2 / 3
    loop = [boot + every * k for k in range(4)]
    settled = loop[-1] + window
    scraped = _minutes(2)
    boots: dict[dt.timedelta, dt.timedelta | Literal['stale'] | None] = {start: up}
    for at in loop:
        boots |= {at - MARGIN: STALE, at + scraped: at}
    yield Case(
        'a node keeps booting',
        [_boot_times('node-a', boots, settled + window)],
        [
            *(
                check
                for at, following in zip(loop, [*loop[1:], settled - scraped], strict=True)
                for check in steady(at + scraped + MARGIN, following + scraped - MARGIN, booted('node-a', at))
            ),
            *quiet(settled + MARGIN),
        ],
    )
    again = _minutes(20)
    yield Case(
        'a node boots, and its machine is made again under its name inside the window',
        [
            _boot_times('node-a', {start: up, down: STALE, back: boot, again - MARGIN: STALE}, until),
            _boot_times('node-a', {again + scraped: again}, until, instance='node-a.replaced:9100'),
        ],
        [
            Check(again, rule['alert'], [booted('node-a', boot)]),
            Check(again + scraped + MARGIN, rule['alert'], [booted('node-a', again)]),
            Check(boot + window + MARGIN, rule['alert'], [booted('node-a', again)]),
            *quiet(again + window + MARGIN),
        ],
    )


def _gpu_allocatable(
    node: str,
    *,
    i915: Mapping[dt.timedelta, Point] | None = None,
    monitoring: Mapping[dt.timedelta, Point] | None = None,
    until: dt.timedelta,
    publisher: Labels = KSM,
    stops: dt.timedelta | None = None,
) -> list[Series]:
    """A GPU node's allocatable Intel GPU resources as kube-state-metrics publishes them."""
    built: list[Series] = []
    for resource, points in (('gpu_intel_com_i915', i915), ('gpu_intel_com_monitoring', monitoring)):
        if points is None:
            continue
        samples = dict(points)
        if stops is not None:
            samples[stops] = STALE
        built.append(
            series('kube_node_status_allocatable', {'node': node, 'resource': resource, **publisher}, samples, until)
        )
    return built


def _gpu(group: Group) -> Iterator[Case]:
    """A node that stops offering Intel GPU allocatable capacity raises one alert per node.

    Fires when `gpu_intel_com_i915` reads 0 for `pending` (with or without a
    `gpu_intel_com_monitoring` series), or when `gpu_intel_com_i915` is absent
    while `gpu_intel_com_monitoring` stays positive. Stays silent when
    `gpu_intel_com_i915 > 0`, when the drop lasts for two scrapes or less than
    `pending`, and on nodes carrying no Intel GPU series. The two-scrape case
    is timed by the program's scrape and evaluation intervals rather than by
    the rule, so it holds the floor of whatever `for` the rule declares.
    Survives a restart or move of kube-state-metrics without resetting the hold
    or duplicating the alert.
    """
    rule = group.rule('NodeGpuUnavailable')
    unavailable = Alert(rule, {'node': 'worker'}, 'worker')
    pending = _pending(rule)
    assert pending > MARGIN, f'{rule["alert"]}: pending {pending} must exceed {MARGIN}'
    start = dt.timedelta(0)
    until = _minutes(40)
    other = [series('kube_node_status_allocatable', {'node': 'cp-1', 'resource': 'cpu', **KSM}, {start: 4}, until)]

    yield Case(
        'a node offers the Intel GPU and another node has none',
        [*_gpu_allocatable('worker', i915={start: 8}, monitoring={start: 1}, until=until), *other],
        [Check(_minutes(30), rule['alert'])],
    )
    down = _minutes(5)
    yield Case(
        'a node reports zero Intel GPU allocatable capacity',
        [*_gpu_allocatable('worker', i915={start: 8, down: 0}, monitoring={start: 1}, until=until), *other],
        [
            Check(down + pending - MARGIN, rule['alert']),
            Check(down + pending + MARGIN, rule['alert'], [unavailable]),
        ],
    )
    yield Case(
        'a node reports zero Intel GPU allocatable capacity without a monitoring series',
        [*_gpu_allocatable('worker', i915={start: 8, down: 0}, monitoring=None, until=until), *other],
        [
            Check(down + pending - MARGIN, rule['alert']),
            Check(down + pending + MARGIN, rule['alert'], [unavailable]),
        ],
    )
    yield Case(
        'Intel GPU allocatable capacity drops to zero for less than the pending',
        [
            *_gpu_allocatable(
                'worker', i915={start: 8, down: 0, down + pending - MARGIN: 8}, monitoring={start: 1}, until=until
            ),
            *other,
        ],
        [
            Check(down + pending - 2 * MARGIN, rule['alert']),
            Check(down + pending + MARGIN, rule['alert']),
        ],
    )
    # Zero GPU capacity for two scrapes is read for at most two scrapes and an
    # evaluation, which no `for` worth declaring fires inside.
    blip = 2 * SCRAPE_INTERVAL
    yield Case(
        'Intel GPU allocatable capacity drops to zero for two scrapes',
        [
            *_gpu_allocatable('worker', i915={start: 8, down: 0, down + blip: 8}, monitoring={start: 1}, until=until),
            *other,
        ],
        [
            Check(down + EVALUATION_INTERVAL * k, rule['alert'])
            for k in range((blip + EVALUATION_INTERVAL) // EVALUATION_INTERVAL + 1)
        ],
    )
    yield Case(
        'Intel GPU monitoring is present while i915 is absent from the start',
        [*_gpu_allocatable('worker', i915=None, monitoring={start: 1}, until=until), *other],
        [
            Check(start + pending - MARGIN, rule['alert']),
            Check(start + pending + MARGIN, rule['alert'], [unavailable]),
        ],
    )
    yield Case(
        'Intel GPU i915 disappears while monitoring stays positive',
        [*_gpu_allocatable('worker', i915={start: 8, down: STALE}, monitoring={start: 1}, until=until), *other],
        [
            Check(down + TARGET_DOWN_PENDING + pending - MARGIN, rule['alert']),
            Check(down + SERIES_BRIDGE + pending + MARGIN, rule['alert'], [unavailable]),
        ],
    )
    yield Case(
        'a node without i915 as two kube-state-metrics pods report it',
        [
            *_gpu_allocatable('worker', i915={start: 8, down: 0}, monitoring={start: 1}, until=until),
            *_gpu_allocatable('worker', i915={start: 8, down: 0}, monitoring={start: 1}, until=until, publisher=MOVED),
            *other,
        ],
        [Check(down + pending + MARGIN, rule['alert'], [unavailable])],
    )
    inside = down + pending / 2
    firing = down + pending + 2 * MARGIN
    again = {**KSM, 'instance': '10.0.0.3:8080'}
    yield Case(
        'kube-state-metrics moves to a new pod inside the hold of a node GPU unavailable, and again while it fires',
        [
            *_gpu_allocatable('worker', i915={start: 8, down: 0}, monitoring={start: 1}, until=until, stops=inside),
            *_gpu_allocatable(
                'worker',
                i915={inside + RESTART: 0},
                monitoring={inside + RESTART: 1},
                until=until,
                publisher=MOVED,
                stops=firing,
            ),
            *_gpu_allocatable(
                'worker',
                i915={firing + RESTART: 0},
                monitoring={firing + RESTART: 1},
                until=until,
                publisher=again,
            ),
            *other,
        ],
        [
            Check(down + pending - MARGIN, rule['alert']),
            Check(down + pending + MARGIN, rule['alert'], [unavailable]),
            *(
                Check(firing + EVALUATION_INTERVAL * k, rule['alert'], [unavailable])
                for k in range((RESTART + 2 * SCRAPE_INTERVAL) // EVALUATION_INTERVAL + 1)
            ),
        ],
    )


# -- workloads ----------------------------------------------------------------------

#: The container every pod of the workload family's cases runs.
CONTAINER = 'server'

#: The labels Envoy's series of the gate's check carry beside their own, as its scrape writes them.
ENVOY = {JOB_LABEL: CILIUM_ENVOY_JOB, 'instance': '10.0.0.1:9964', 'envoy_http_conn_manager_prefix': 'ingress'}


#: The series Envoy counts the gate's check errors in, which `gate_check_errors` reads.
GATE_ERRORS = 'envoy_http_ext_authz_error'

#: The labels Envoy's series of a cluster carry beside the cluster's name, as its scrape writes them.
ENVOY_CLUSTER = {JOB_LABEL: CILIUM_ENVOY_JOB, 'instance': '10.0.0.1:9964'}

#: The clusters the cases' Envoys forward to, as Envoy names them: the gate's
#: check of `internet-gw`, the backend of a route that answers single requests,
#: the backend of a route of an application whose row holds a request open,
#: the balancer's node check, a Service of the Gateways' own namespace, and a
#: route's backend in another namespace of the platform's.
GATE_CLUSTER = f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-internet-gw/http_serving-system_authelia_9091'
ROUTE_CLUSTER = f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-internet-gw/app_web_8080'
(HELD_OPEN_APPLICATION, *_) = (
    application
    for application, exposure in conventions.routes.EXPOSURES.items()
    if any(
        isinstance(row := conventions.routes.unwrapped(it), conventions.routes.Route)
        and row.answers is conventions.routes.Answers.HELD_OPEN
        for it in exposure.routes
    )
)
HELD_CLUSTER = f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-internet-gw/{HELD_OPEN_APPLICATION}_web_8384'
NODE_CHECK_CLUSTER = (
    f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-internet-gw/{conventions.GATEWAY_NAMESPACE}_node-check_8080'
)
PLATFORM_ROUTE_CLUSTER = (
    f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-internet-gw/{conventions.MONITORING_NAMESPACE}_grafana_80'
)

#: Envoy's count of a cluster's requests by code, its count of them all, and its histogram of their time.
UPSTREAM_REQUESTS = 'envoy_cluster_upstream_rq'
UPSTREAM_TIME = 'envoy_cluster_upstream_rq_time'

#: The edges the cases write Envoy's histogram with, in milliseconds, `+Inf` last.
ENVOY_EDGES = ('250', '1000', '2500', '+Inf')

#: How many requests a cluster's histogram observes a step in these cases.
REQUESTS = 4.0


def _cluster(name: str) -> dict[str, str]:
    return {**ENVOY_CLUSTER, 'envoy_cluster_name': name}


def _upstream_time(cluster: str, phases: Mapping[dt.timedelta, str | None], until: dt.timedelta) -> list[Series]:
    """Envoy's histogram of a cluster's upstream time: from each phase's time, `REQUESTS` a step in the bucket ending at its edge, or none."""

    def growth(phase: str | None, edge: str) -> float:
        reached = phase is not None and ENVOY_EDGES.index(edge) >= ENVOY_EDGES.index(phase)
        return REQUESTS if reached else 0.0

    labels = _cluster(cluster)
    return [
        *(
            counter(
                f'{UPSTREAM_TIME}_bucket',
                {**labels, 'le': edge},
                {at: growth(phase, edge) for at, phase in phases.items()},
                until,
            )
            for edge in ENVOY_EDGES
        ),
        counter(
            f'{UPSTREAM_TIME}_count',
            labels,
            {at: growth(phase, '+Inf') for at, phase in phases.items()},
            until,
        ),
    ]


def _answered(cluster: str, code: str, begins: dt.timedelta, steps: int, until: dt.timedelta) -> Series:
    """Envoy's count of a cluster's responses of one code: a series from its first, `begins`, rising one a step for `steps` steps."""
    return series(
        UPSTREAM_REQUESTS,
        {**_cluster(cluster), 'envoy_response_code': code},
        {begins + SCRAPE_INTERVAL * step: float(step + 1) for step in range(steps)},
        until,
    )


def _requested(cluster: str, until: dt.timedelta, slope: float = 1.0) -> Series:
    """Envoy's count of every request of a cluster, rising `slope` a step."""
    return counter(f'{UPSTREAM_REQUESTS}_total', _cluster(cluster), {dt.timedelta(0): slope}, until)


def _seconds(lower: float, upper: float) -> float:
    """The 99th percentile, in seconds, of observations all in one bucket of Envoy's, in milliseconds."""
    return _p99(lower, upper) / 1000


def _window(name: str) -> dt.timedelta:
    """The window of the one reading named `name`."""
    (found,) = (reading.window for reading in readings.READINGS if reading.name == name)
    return found


def _held(pod: str) -> dict[str, str]:
    """The labels a reading of the container of `pod`, in the namespace `app`, keeps."""
    return {'namespace': 'app', 'pod': pod, 'container': CONTAINER}


def _container(rule: Rule, pod: str, count: float | None = None) -> Alert:
    """The alert of `rule` over the container of `pod`, which it names by its namespace, pod and name."""
    held = _held(pod)
    return Alert(rule, held, f'{held["namespace"]}/{pod}/{held["container"]}', count=count)


def _workload(rule: Rule, kind: str, name: str, ready: int, asked: int) -> Alert:
    """The alert of `rule` over the workload `name` of `kind` in the namespace `app`, `ready` of its `asked` replicas ready."""
    return Alert(rule, {'namespace': 'app', kind: name}, f'app/{name}', f'就绪 {ready}/{asked}')


def _route(rule: Rule, cluster: str, *, reading: str | None = None, count: float | None = None) -> Alert:
    """The alert of `rule` over the route whose backend Envoy names `cluster`, which it names by the backend and the Gateway."""
    gateway, backend = cluster.removeprefix(f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-').split('/')
    namespace, service, port = backend.split('_')
    return Alert(rule, {'envoy_cluster_name': cluster}, f'{namespace}/{service}:{port}@{gateway}', reading, count)


def _restarts(pod: str, counts: Mapping[dt.timedelta, Point], until: dt.timedelta, target: Labels = KSM) -> Series:
    """kube-state-metrics' restart count of the container of `pod`: each of `counts` from its time on."""
    return series('kube_pod_container_status_restarts_total', {**_held(pod), **target}, counts, until)


def _terminations(pod: str, ended: Sequence[tuple[dt.timedelta, str]], until: dt.timedelta) -> list[Series]:
    """kube-state-metrics' last termination of the container of `pod`, ending at each of `ended` for its reason.

    Its reason is one series, under the reason, which ends at the next
    termination; its time is one series, the termination's.
    """
    reasons: dict[str, dict[dt.timedelta, Point]] = {}
    for k, (at, reason) in enumerate(ended):
        reasons.setdefault(reason, {})[at] = 1.0
        if k + 1 < len(ended) and ended[k + 1][1] != reason:
            reasons[reason][ended[k + 1][0]] = STALE
    labels = {**_held(pod), **KSM}
    return [
        *(
            series('kube_pod_container_status_last_terminated_reason', {**labels, 'reason': reason}, points, until)
            for reason, points in reasons.items()
        ),
        series(
            'kube_pod_container_status_last_terminated_timestamp',
            labels,
            {at: timestamp(at) for at, _ in ended},
            until,
        ),
    ]


def _replicas(
    kind: str,
    name: str,
    asked: float,
    ready: Mapping[dt.timedelta, Point],
    until: dt.timedelta,
    created: dt.timedelta = dt.timedelta(0),
    publisher: Labels = KSM,
    stops: dt.timedelta | None = None,
) -> list[Series]:
    """kube-state-metrics' replicas of the workload `name` of `kind`, in the namespace `app`: those it asks for from `created`, and those ready.

    `publisher` is the target that scrapes them. Where `stops` is given, each
    series gets a stale marker there and no sample after it.
    """
    metrics = {
        'deployment': ('kube_deployment_spec_replicas', 'kube_deployment_status_replicas_ready'),
        'statefulset': ('kube_statefulset_replicas', 'kube_statefulset_status_replicas_ready'),
        'daemonset': ('kube_daemonset_status_desired_number_scheduled', 'kube_daemonset_status_number_ready'),
    }
    labels = {'namespace': 'app', kind: name, **publisher}
    wanted, held = metrics[kind]
    published: list[tuple[str, dict[dt.timedelta, Point]]] = [(wanted, {created: asked}), (held, dict(ready))]
    if stops is not None:
        for _, points in published:
            points[stops] = STALE
    return [series(metric, labels, points, until) for metric, points in published]


def workloads(group: Group) -> Iterator[Case]:
    """Each reading of the workloads crossing its budget and staying inside it, and the legacy cluster's alone.

    Where an expression reads more than one series, the case holds what the
    join or the difference decides: a pod recreated under its name and a
    move of kube-state-metrics for the restarts, and an OOM kill followed by
    a termination of another reason for the kills. A move of
    kube-state-metrics while a workload is short leaves its alert firing
    through the gap, and through the window's start passing over the gap a
    window later.
    """
    start = dt.timedelta(0)
    hour = dt.timedelta(hours=1)
    restart = group.rule('ContainerRestartLoop')
    window = _window('container_restarts')
    first = _minutes(30)
    second = first + window / 2
    until = first + window + _minutes(10)
    # A platform container's restarts are a diagnostic: recorded, and no alert.
    platform = {'namespace': conventions.CILIUM_NAMESPACE, 'pod': 'cilium-operator-6d5f', 'container': CONTAINER}
    looping = [
        _restarts('once-7c9f2', {start: 0, first: 1}, until),
        _restarts('twice-7c9f2', {start: 0, first: 1, second: 2}, until),
        _restarts('steady-7c9f2', {start: 0}, until),
        series('kube_pod_container_status_restarts_total', {**platform, **KSM}, {start: 0, first: 1, second: 2}, until),
    ]
    yield Case(
        "one application's container restarts once within two hours, another twice, a third never, and a "
        'platform container twice',
        looping,
        [
            Check(second - MARGIN, restart['alert']),
            Check(second + MARGIN, restart['alert'], [_container(restart, 'twice-7c9f2', 2)]),
            Check(first + window + MARGIN, restart['alert']),
        ],
        samples=[
            Sample(
                second + MARGIN,
                group.record('container_restarts'),
                [(_held('once-7c9f2'), 1), (_held('twice-7c9f2'), 2), (platform, 2), ({}, 0)],
            ),
        ],
    )
    # A StatefulSet's pod is recreated under its name, which carries its
    # series on from the old pod's count down to 0, and restarts once; and
    # kube-state-metrics moves to a new pod, under which a container that
    # restarted long before is read again from its whole count.
    gone, again, once_more, move = _minutes(20), _minutes(22), _minutes(60), _minutes(40)
    until = hour + _minutes(30)
    yield Case(
        'a pod is recreated under its name and restarts once, and kube-state-metrics moves',
        [
            _restarts('redis-0', {start: 5, gone: STALE, again: 0, once_more: 1}, until),
            _restarts('steady-7c9f2', {start: 7, move: STALE}, until),
            _restarts('steady-7c9f2', {move + SCRAPE_INTERVAL: 7}, until, MOVED),
        ],
        [Check(at, restart['alert']) for at in (once_more + MARGIN, move + MARGIN, until)],
    )
    killed = group.rule('ContainerOomKilled')
    kill, earlier, error = _minutes(10), _minutes(2), _minutes(20)
    until = _minutes(30)
    yield Case(
        'a container killed for its memory, and one killed for it before it ends in an error',
        [
            _restarts('killed-7c9f2', {start: 0, kill: 1}, until),
            *_terminations('killed-7c9f2', [(kill, 'OOMKilled')], until),
            _restarts('error-7c9f2', {start: 0, earlier: 1, error: 2}, until),
            *_terminations('error-7c9f2', [(earlier, 'OOMKilled'), (error, 'Error')], until),
        ],
        [
            Check(kill - MARGIN, killed['alert']),
            Check(kill + MARGIN, killed['alert'], [_container(killed, 'killed-7c9f2')]),
            Check(error + MARGIN, killed['alert']),
        ],
        samples=[
            Sample(kill + MARGIN, group.record('containers_oom_killed'), [(_held('killed-7c9f2'), 1), ({}, 0)]),
            Sample(error + MARGIN, group.record('containers_oom_killed'), [({}, 0)]),
        ],
    )
    short = group.rule('WorkloadShort')
    held = _window('workloads_short')
    down = _minutes(5)
    until = down + held + _minutes(10)
    both = [_workload(short, 'statefulset', 'db', 0, 1), _workload(short, 'daemonset', 'agent', 2, 3)]
    yield Case(
        'a Deployment rolls out inside the window, a StatefulSet and a DaemonSet stay short',
        [
            *_replicas('deployment', 'web', 2, {start: 2, down: 1, down + held - 2 * MARGIN: 2}, until),
            *_replicas('statefulset', 'db', 1, {start: 1, down: 0}, until),
            *_replicas('daemonset', 'agent', 3, {start: 3, down: 2}, until),
        ],
        [Check(down + held - MARGIN, short['alert']), Check(down + held + MARGIN, short['alert'], both)],
        samples=[
            Sample(
                down + held + MARGIN,
                group.record('workloads_short'),
                [
                    ({'namespace': 'app', 'statefulset': 'db'}, 1),
                    ({'namespace': 'app', 'daemonset': 'agent'}, 1),
                    ({}, 0),
                ],
            ),
        ],
    )
    moves = down + held + 2 * MARGIN
    back = moves + RESTART
    until = back + held + 2 * MARGIN
    db = [_workload(short, 'statefulset', 'db', 0, 1)]
    # The reading's queries read kube-state-metrics' series at an instant,
    # which have none in the gap, so it renders nothing there.
    unread = [replace(alert, reading='') for alert in db]
    gap = range((RESTART + 2 * SCRAPE_INTERVAL) // EVALUATION_INTERVAL + 1)
    yield Case(
        'kube-state-metrics moves to a new pod while a StatefulSet stays short',
        [
            *_replicas('statefulset', 'db', 1, {start: 1, down: 0}, until, stops=moves),
            *_replicas('statefulset', 'db', 1, {back: 0}, until, back, MOVED),
        ],
        [
            Check(down + held + MARGIN, short['alert'], db),
            *(
                Check(at, short['alert'], unread if moves <= at < back else db)
                for at in (moves + EVALUATION_INTERVAL * k + offset for offset in (dt.timedelta(0), held) for k in gap)
            ),
        ],
    )
    # A Deployment created inside the window, short from its first sample as
    # its image pulls: it is read once a whole window of it has passed.
    created = _minutes(5)
    until = created + held + _minutes(5)
    yield Case(
        'a Deployment is created short of its replicas',
        _replicas('deployment', 'new', 1, {created: 0}, until, created),
        [
            Check(created + held - MARGIN, short['alert']),
            Check(created + held + MARGIN, short['alert'], [_workload(short, 'deployment', 'new', 0, 1)]),
        ],
    )
    errors = group.rule('GateCheckErrors')
    pending = _pending(errors)
    begins = _minutes(5)
    until = begins + pending + _minutes(10)
    yield Case(
        "the gate's check fails for a rollout of the portal",
        [counter(GATE_ERRORS, ENVOY, {begins: 1, begins + _minutes(2): 0}, until)],
        [Check(at, errors['alert']) for at in (begins + pending + MARGIN, until)],
    )
    yield Case(
        "the gate's check fails on",
        [counter(GATE_ERRORS, ENVOY, {begins: 1}, until)],
        [
            Check(begins + pending - MARGIN, errors['alert']),
            Check(begins + pending + 2 * MARGIN, errors['alert'], [Alert(errors, count=10)]),
        ],
        samples=[Sample(begins + pending + 2 * MARGIN, group.record('gate_check_errors'), [({}, 10)])],
    )
    # Envoy's scrape stops for four of the reading's windows and resumes with
    # the count it held before: no error is read for the count, and the
    # reading has no value until a whole window has been read again.
    window = _window('gate_check_errors')
    stops, resumes = _minutes(5), _minutes(5) + 4 * window
    until = resumes + window + 2 * MARGIN
    resumed = series(GATE_ERRORS, ENVOY, {start: 5.0, stops: None, resumes: 5.0}, until)
    yield Case(
        "Envoy's scrape resumes after a gap with the count it held",
        [resumed],
        [Check(at, errors['alert']) for at in (resumes + MARGIN, until)],
        samples=[
            Sample(resumes + MARGIN, group.record('gate_check_errors')),
            Sample(resumes + window + 2 * MARGIN, group.record('gate_check_errors'), [({}, 0)]),
        ],
    )
    yield from _front_door(group)
    yield Case(
        "the legacy cluster's workloads alone",
        _legacy(
            [
                *looping,
                *_replicas('statefulset', 'db', 1, {start: 0}, _minutes(30)),
                _answered(ROUTE_CLUSTER, '503', start, 60, _minutes(30)),
                _requested(ROUTE_CLUSTER, _minutes(30)),
                *_upstream_time(ROUTE_CLUSTER, {start: '2500'}, _minutes(30)),
                *_upstream_time(GATE_CLUSTER, {start: '2500'}, _minutes(30)),
            ]
        ),
        samples=_empty(group, _minutes(20)),
    )


def _front_door(group: Group) -> Iterator[Case]:
    """Each route's errors and time, and the gate's check's time, each crossing its budget and staying inside it.

    Where a reading selects clusters, the case holds what the selection
    decides: a `501` and the gate's check's own `5xx` are no route's error, a
    route that holds a request open is bound by no latency, and a route's
    backend answering slowly is not the gate's check. A front that refuses
    every request itself is told from one whose backend fails.
    """
    start = dt.timedelta(0)
    errors = group.rule('RouteErrors')
    pending = _pending(errors)
    begins = _minutes(5)
    until = begins + pending + _minutes(10)
    steps = (until - begins) // SCRAPE_INTERVAL + 1
    yield Case(
        "a route's backend fails for a rollout",
        [_requested(ROUTE_CLUSTER, until), _answered(ROUTE_CLUSTER, '503', begins, 4, until)],
        [Check(at, errors['alert']) for at in (begins + pending + MARGIN, until)],
    )
    # The code's series starts at the first error, which is counted: the
    # sample is at a step of both the scrape and the evaluation.
    read = _minutes(3)
    window = _window('route_errors')
    yield Case(
        "a route's backend fails on",
        [_requested(ROUTE_CLUSTER, until), _answered(ROUTE_CLUSTER, '503', begins, steps, until)],
        [
            Check(begins + pending - MARGIN, errors['alert']),
            Check(
                begins + pending + 2 * MARGIN,
                errors['alert'],
                [_route(errors, ROUTE_CLUSTER, count=window // SCRAPE_INTERVAL)],
            ),
        ],
        samples=[
            Sample(
                begins + read,
                group.record('route_errors'),
                [({'envoy_cluster_name': ROUTE_CLUSTER}, read // SCRAPE_INTERVAL + 1)],
            )
        ],
    )
    yield Case(
        "a route answers 501s, the gate's check and the node check fail, and so does a route in the platform's namespace",
        [
            _requested(ROUTE_CLUSTER, until),
            _answered(ROUTE_CLUSTER, '501', begins, steps, until),
            _requested(GATE_CLUSTER, until),
            _answered(GATE_CLUSTER, '503', begins, steps, until),
            _requested(NODE_CHECK_CLUSTER, until),
            _answered(NODE_CHECK_CLUSTER, '503', begins, steps, until),
            _requested(PLATFORM_ROUTE_CLUSTER, until),
            _answered(PLATFORM_ROUTE_CLUSTER, '503', begins, steps, until),
        ],
        [
            Check(
                begins + pending + 2 * MARGIN,
                errors['alert'],
                [_route(errors, PLATFORM_ROUTE_CLUSTER, count=window // SCRAPE_INTERVAL)],
            )
        ],
        samples=[
            Sample(
                begins + pending,
                group.record('route_errors'),
                [
                    ({'envoy_cluster_name': ROUTE_CLUSTER}, 0),
                    ({'envoy_cluster_name': PLATFORM_ROUTE_CLUSTER}, _window('route_errors') // SCRAPE_INTERVAL),
                ],
            )
        ],
    )
    # Envoy's scrape stops for four of the reading's windows, as across a loss
    # of the home uplink, and resumes with the counts it held: no error is read
    # for the count, and the route reads 0.
    stops, resumes = _minutes(5), _minutes(5) + 4 * window
    until = resumes + window + 2 * MARGIN
    cluster = _cluster(ROUTE_CLUSTER)
    yield Case(
        "Envoy's scrape of a route's counts resumes after a gap with the counts it held",
        [
            series(f'{UPSTREAM_REQUESTS}_total', cluster, {start: 50.0, stops: None, resumes: 50.0}, until),
            series(
                UPSTREAM_REQUESTS,
                {**cluster, 'envoy_response_code': '503'},
                {start: 5.0, stops: None, resumes: 5.0},
                until,
            ),
        ],
        [Check(at, errors['alert']) for at in (resumes + MARGIN, until)],
        samples=[
            Sample(resumes + MARGIN, group.record('route_errors'), [({'envoy_cluster_name': ROUTE_CLUSTER}, 0)]),
        ],
    )
    slow, routes = group.rule('GateCheckSlow'), group.rule('RouteSlow')
    held = _pending(slow)
    turns = _minutes(10)
    until = turns + held + _minutes(5)
    yield Case(
        "the gate's checks answer past a second for the first minutes after the portal's rollout",
        _upstream_time(GATE_CLUSTER, {start: '250', turns: '2500', turns + _minutes(2): '250'}, until),
        [Check(at, slow['alert']) for at in (turns + held + MARGIN, until)],
    )
    yield Case(
        "the gate's checks answer past a second on",
        _upstream_time(GATE_CLUSTER, {start: '250', turns: '2500'}, until),
        [
            Check(turns + held - MARGIN, slow['alert']),
            Check(
                turns + held + 2 * MARGIN,
                slow['alert'],
                [Alert(slow, reading=f'最慢 1%：{humanized(dt.timedelta(seconds=_seconds(1000, 2500)))}')],
            ),
        ],
        samples=[
            Sample(turns - MARGIN, group.record('gate_check_seconds'), [({}, _seconds(0, 250))]),
            Sample(until, group.record('gate_check_seconds'), [({}, _seconds(1000, 2500))]),
        ],
    )
    yield Case(
        "a route's backend answers past a second for one request's window",
        _upstream_time(ROUTE_CLUSTER, {start: '250', turns: '2500', turns + SCRAPE_INTERVAL: '250'}, until),
        [Check(at, routes['alert']) for at in (turns + _pending(routes) + MARGIN, until)],
    )
    yield Case(
        "a route's backend and a route held open answer past a second, beside quick checks",
        [
            *_upstream_time(GATE_CLUSTER, {start: '250'}, until),
            *_upstream_time(ROUTE_CLUSTER, {start: '250', turns: '2500'}, until),
            *_upstream_time(HELD_CLUSTER, {start: '2500'}, until),
        ],
        [
            Check(turns + _pending(routes) - MARGIN, routes['alert']),
            Check(
                turns + _pending(routes) + 2 * MARGIN,
                routes['alert'],
                [
                    _route(
                        routes,
                        ROUTE_CLUSTER,
                        reading=f'最慢 1%：{humanized(dt.timedelta(seconds=_seconds(1000, 2500)))}',
                    )
                ],
            ),
            Check(until, slow['alert']),
        ],
        samples=[
            Sample(until, group.record('gate_check_seconds'), [({}, _seconds(0, 250))]),
            Sample(
                until,
                group.record('route_seconds'),
                [
                    ({'envoy_cluster_name': ROUTE_CLUSTER}, _seconds(1000, 2500)),
                    ({'envoy_cluster_name': HELD_CLUSTER}, _seconds(1000, 2500)),
                ],
            ),
        ],
    )
    yield Case(
        "Envoy publishes the gate's and a route's clusters, and no request comes",
        [
            *_upstream_time(GATE_CLUSTER, {start: None}, until),
            *_upstream_time(ROUTE_CLUSTER, {start: None}, until),
        ],
        [Check(until, slow['alert']), Check(until, routes['alert'])],
        samples=[
            Sample(until, group.record('gate_check_seconds'), [({}, 0)]),
            Sample(until, group.record('route_seconds'), [({'envoy_cluster_name': ROUTE_CLUSTER}, 0)]),
        ],
    )
    # Both nodes answer `5xx` alone from `begins` on: a cloud node's Envoy that
    # refuses every request before its router, its own and the balancer's node
    # check among them, and still asks the portal; and the worker's, whose one
    # route asked for has no endpoint. A third node's Envoy redirects every
    # request it is asked and forwards none, which is no error.
    front = group.rule('FrontErrors')
    window = _minutes(5)
    fires = begins + window + _pending(front)
    until = fires + _minutes(5)

    def envoy(node: str, metric: str, slopes: Mapping[dt.timedelta, float], **labels: str) -> Series:
        return counter(metric, {JOB_LABEL: CILIUM_ENVOY_JOB, 'node': node, **labels}, slopes, until)

    fails: Mapping[dt.timedelta, float] = {begins: 1}
    refuses: Mapping[dt.timedelta, float] = {start: 1, begins: 0}
    yield Case(
        "a cloud node's front refuses every request, and the worker's finds no endpoint of a route's backend",
        [
            *(
                envoy(
                    node,
                    'envoy_http_downstream_rq_xx',
                    fails,
                    envoy_http_conn_manager_prefix='listener-secure',
                    envoy_response_code_class='5',
                )
                for node in (CONTROL, WORKER)
            ),
            envoy(
                conventions.CLOUD_NODES[1],
                'envoy_http_downstream_rq_xx',
                {start: 1},
                envoy_http_conn_manager_prefix='listener-insecure',
                envoy_response_code_class='3',
            ),
            envoy(CONTROL, SENT, refuses, envoy_cluster_name=NODE_CHECK_CLUSTER),
            envoy(CONTROL, SENT, {start: 1}, envoy_cluster_name=GATE_CLUSTER),
            envoy(WORKER, SENT, {}, envoy_cluster_name=ROUTE_CLUSTER),
            envoy(WORKER, NO_ENDPOINT, fails, envoy_cluster_name=ROUTE_CLUSTER),
            envoy(WORKER, UPSTREAM_REQUESTS, fails, envoy_cluster_name=ROUTE_CLUSTER, envoy_response_code='503'),
        ],
        [
            Check(fires - MARGIN, front['alert']),
            Check(
                fires + 2 * MARGIN,
                front['alert'],
                [Alert(front, {'node': CONTROL}, CONTROL, count=window // SCRAPE_INTERVAL)],
            ),
            Check(
                fires + 2 * MARGIN,
                errors['alert'],
                [_route(errors, ROUTE_CLUSTER, count=window // SCRAPE_INTERVAL)],
            ),
        ],
    )


# -- portal ---------------------------------------------------------------------------


def portal(group: Group) -> Iterator[Case]:
    """The gate's checks by outcome over two Envoys, the requests to each route, and the portal's verifications; and the legacy cluster's alone."""
    until = _minutes(20)
    start = dt.timedelta(0)
    other = {**ENVOY, 'instance': '10.0.0.2:9964'}
    inputs = [
        counter('envoy_http_ext_authz_ok', ENVOY, {start: 15}, until),
        counter('envoy_http_ext_authz_ok', other, {start: 15}, until),
        counter('envoy_http_ext_authz_denied', ENVOY, {start: 15}, until),
        counter(GATE_ERRORS, ENVOY, {start: 1}, until),
        _requested(ROUTE_CLUSTER, until, 30),
        _requested(GATE_CLUSTER, until, 30),
        _requested(NODE_CHECK_CLUSTER, until, 30),
        counter('authelia_authn', {**PORTAL_TARGET, 'success': 'true', 'banned': 'false'}, {start: 15}, until),
        counter('authelia_authn', {**PORTAL_TARGET, 'success': 'false', 'banned': 'false'}, {start: 30}, until),
    ]
    at = _minutes(15)
    yield Case(
        'checks, requests and verifications at a steady rate',
        inputs,
        samples=[
            Sample(at, group.record('gate_checks'), [({'outcome': 'ok'}, 1.0), ({'outcome': 'denied'}, 0.5)]),
            Sample(at, group.record('gated_requests'), [({'envoy_cluster_name': ROUTE_CLUSTER}, 1.0)]),
            Sample(
                at, group.record('portal_verifications'), [({'success': 'true'}, 30.0), ({'success': 'false'}, 60.0)]
            ),
        ],
    )
    yield Case("the legacy cluster's portal alone", _legacy(inputs), samples=_empty(group, at))


# -- hath-readings ----------------------------------------------------------------------


def hath_readings(group: Group) -> Iterator[Case]:
    """hath's contacts, failed calls and answered requests: at a steady rate, with no line written, and across an exporter that stops and comes back; and the legacy cluster's alone."""
    until = _minutes(30)
    at = _minutes(20)
    start = dt.timedelta(0)
    steps = _window('hath_requests') // SCRAPE_INTERVAL
    contacts, failures, requests = (
        group.record(name) for name in ('hath_server_contacts', 'hath_still_alive_failures', 'hath_requests')
    )
    reporting = series('up', HATH_TARGET, {start: 1}, until)
    inputs = [
        reporting,
        counter(HATH_CONTACTS, HATH_TARGET, {start: 1}, until),
        counter(HATH_FAILURES, HATH_UNANSWERED, {start: 1}, until),
        counter(HATH_REQUESTS, HATH_ANSWERED, {start: 2}, until),
        counter(HATH_REQUESTS, HATH_FORBIDDEN, {start: 1}, until),
    ]
    yield Case(
        'hath-readings: each counter at a steady rate, and a 0 beside those told apart by a label',
        inputs,
        samples=[
            Sample(at, contacts, [({}, steps)]),
            Sample(at, failures, [({'kind': 'no_response'}, steps), ({}, 0)]),
            Sample(
                at,
                requests,
                [
                    ({'kind': 'file', 'code': '200'}, 2 * steps),
                    ({'kind': 'file', 'code': '403'}, steps),
                    ({}, 0),
                ],
            ),
        ],
    )
    yield Case(
        'hath-readings: no counter has a series, and the exporter reports',
        [reporting],
        samples=[Sample(at, record, [({}, 0)]) for record in (contacts, failures, requests)],
    )
    failed, stops = _minutes(5), _minutes(30)
    window = _window('hath_still_alive_failures')
    back = stops + 2 * window
    later = back + window + 2 * MARGIN
    yield Case(
        'hath-readings: a failure is counted, and the exporter stops for longer than the window and comes back',
        [
            series('up', HATH_TARGET, {start: 1, stops: 0, back: 1}, later),
            series(HATH_FAILURES, HATH_UNANSWERED, {failed: 1, stops: STALE, back: 1}, later),
        ],
        samples=[
            Sample(failed + window - MARGIN, failures, [({'kind': 'no_response'}, 1), ({}, 0)]),
            # Away, its last samples still in the window; and back, its first
            # window begun before it was.
            *(sample for away in (stops + window / 2, back + window / 2) for sample in _empty(group, away)),
            Sample(later, failures, [({'kind': 'no_response'}, 0), ({}, 0)]),
        ],
    )
    yield Case("hath-readings: the legacy cluster's alone", _legacy(inputs), samples=_empty(group, at))


# -- backup-freshness ---------------------------------------------------------------

#: The labels kube-state-metrics gives each series it publishes off a
#: database's store, beside those of its configuration
#: (`components.monitoring.custom_resources.OBJECT_STORE`).
OBJECT_STORE = {
    'customresource_group': 'barmancloud.cnpg.io',
    'customresource_version': 'v1',
    KIND_LABEL: 'ObjectStore',
}

#: The same for a VolSync source.
REPLICATION_SOURCE = {
    'customresource_group': 'volsync.backube',
    'customresource_version': 'v1alpha1',
    KIND_LABEL: 'ReplicationSource',
}


def _source(
    name: str,
    retention: conventions.RetentionClass,
    syncs: Sequence[dt.timedelta],
    begins: dt.timedelta,
    until: dt.timedelta,
) -> Series:
    """A VolSync source of the class, in the namespace `app`, that synced at each of `syncs`, over a case from `begins` to `until`."""
    labels = {'namespace': 'app', 'name': name, CLASS_LABEL: retention.name, **REPLICATION_SOURCE, **KSM}
    return _named(BACKUP_SYNC_TIME, labels, syncs, begins, until)


def _store(
    name: str,
    retention: conventions.RetentionClass,
    backups: Mapping[str, Sequence[dt.timedelta]],
    begins: dt.timedelta,
    until: dt.timedelta,
) -> list[Series]:
    """A database's store of the class, in the namespace `app`, created at the time ages count from, and its base backups.

    kube-state-metrics publishes its creation, and a series per server name
    with a successful base backup, whose value is that backup's time.
    """
    labels = {'namespace': 'app', 'name': name, CLASS_LABEL: retention.name, **OBJECT_STORE, **KSM}
    return [
        _named(BASE_BACKUP_STORE_CREATED, labels, [dt.timedelta(0)], begins, until),
        *(
            _named(BASE_BACKUP_TIME, {**labels, SERVER_LABEL: server}, times, begins, until)
            for server, times in backups.items()
        ),
    ]


def _named(
    metric: str, labels: Labels, times: Sequence[dt.timedelta], begins: dt.timedelta, until: dt.timedelta
) -> Series:
    """A series whose value is each of `times` from that time on, over a case from `begins` to `until`."""
    return series(metric, labels, _begun({at: timestamp(at - begins) for at in times}, begins), until - begins)


def _every(period: dt.timedelta, until: dt.timedelta) -> list[dt.timedelta]:
    return [period * k for k in range(until // period + 1)]


def backup_freshness(group: Group) -> Iterator[Case]:
    """For each retention class, a source that stops syncing beside one that keeps syncing; and the same of databases.

    A database's store whose base backups stop, one whose base backups never
    succeed, which its creation stands in for, and one that keeps on; with a
    VolSync source of the stopped store's namespace and name syncing
    throughout, which the rule keeps apart from it by kind. Every class's
    backups are written in every case, the classes apart from the case's own
    backing up throughout, so a rule that read another class's would fire on
    them. A move of kube-state-metrics leaves a stale backup's alert firing
    through the gap in its series (`_backups_restarted`).

    A case begins just ahead of the class's `max_age`, every time in it
    counted from the last backup of the ones that stopped.
    """
    yield from _backups_restarted(group)
    for retention in conventions.RETENTION_CLASSES:
        rule = group.rule('BackupStale', **{CLASS_LABEL: retention.name})
        age = conventions.max_age(retention.period)
        before, after = age - MARGIN, age + MARGIN
        begins, until = before - MARGIN, after
        others = [
            one
            for other in conventions.RETENTION_CLASSES
            if other != retention
            for one in (
                _source(f'{other.name}-data', other, _every(other.period / 2, until), begins, until),
                *_store(
                    f'{other.name}-db', other, {f'{other.name}-db': _every(other.period / 2, until)}, begins, until
                ),
            )
        ]

        def stale_since(
            name: str, kind: str, last: dt.timedelta, at: dt.timedelta, rule: Rule = rule, age: dt.timedelta = age
        ) -> Alert:
            return Alert(
                rule,
                {'namespace': 'app', 'name': name, KIND_LABEL: kind},
                f'app/{name}（{kind}）',
                f'已 {humanized(at - last)} 没成功，允许 {chinese(age)}',
            )

        yield Case(
            f'{retention.name}: one source stops syncing, another keeps on',
            [
                _source('stopped', retention, [dt.timedelta(0)], begins, until),
                _source('syncing', retention, _every(retention.period / 2, until), begins, until),
                *others,
            ],
            [
                Check(before - begins, rule['alert']),
                Check(
                    after - begins, rule['alert'], [stale_since('stopped', 'ReplicationSource', dt.timedelta(0), after)]
                ),
            ],
        )
        stale = [stale_since(name, 'ObjectStore', dt.timedelta(0), after) for name in ('never', 'stopped')]
        yield Case(
            f'{retention.name}: base backups stop on one database, never succeed on another, and keep on on a third',
            [
                *_store('stopped', retention, {'stopped': [dt.timedelta(0)]}, begins, until),
                _source('stopped', retention, _every(retention.period / 2, until), begins, until),
                *_store('never', retention, {}, begins, until),
                *_store('running', retention, {'running': _every(retention.period / 2, until)}, begins, until),
                *others,
            ],
            [Check(before - begins, rule['alert']), Check(after - begins, rule['alert'], stale)],
        )


def _backups_restarted(group: Group) -> Iterator[Case]:
    """kube-state-metrics moving to a new pod while a source's last sync and a store's creation are past the class's age.

    The case runs for minutes, so each time is written older than the class's
    `max_age` at the case's start, and the alert fires from the first
    evaluation on.
    """
    retention = conventions.RETENTION_CLASSES[0]
    rule = group.rule('BackupStale', **{CLASS_LABEL: retention.name})
    old = timestamp(-conventions.max_age(retention.period) - dt.timedelta(hours=1))
    # Each time is this long before the case's start.
    start = dt.timedelta(0)
    moves = _minutes(5)
    back = moves + RESTART
    until = back + _minutes(5)

    def published(publisher: Labels, points: Mapping[dt.timedelta, Point]) -> list[Series]:
        source = {'namespace': 'app', 'name': 'synced', CLASS_LABEL: retention.name, **REPLICATION_SOURCE, **publisher}
        store = {'namespace': 'app', 'name': 'never', CLASS_LABEL: retention.name, **OBJECT_STORE, **publisher}
        return [
            series(BACKUP_SYNC_TIME, source, points, until),
            series(BASE_BACKUP_STORE_CREATED, store, points, until),
        ]

    age = conventions.max_age(retention.period)

    def stale(at: dt.timedelta) -> list[Alert]:
        reading = f'已 {humanized(at + age + dt.timedelta(hours=1))} 没成功，允许 {chinese(age)}'
        return [
            Alert(rule, {'namespace': 'app', 'name': name, KIND_LABEL: kind}, f'app/{name}（{kind}）', reading)
            for name, kind in (('synced', 'ReplicationSource'), ('never', 'ObjectStore'))
        ]

    yield Case(
        f'{retention.name}: kube-state-metrics moves to a new pod while a source and a store are stale',
        [*published(KSM, {start: old, moves: STALE}), *published(MOVED, {back: old})],
        [
            Check(MARGIN, rule['alert'], stale(MARGIN)),
            *(
                Check(at, rule['alert'], stale(at))
                for k in range((RESTART + 2 * SCRAPE_INTERVAL) // EVALUATION_INTERVAL + 1)
                for at in (moves + EVALUATION_INTERVAL * k,)
            ),
        ],
    )


# -- backup-sizes -------------------------------------------------------------------

#: The labels each series the reader serves carries beside its own, and the
#: target of a pod that replaced it.
READER = {JOB_LABEL: backup_sizes.JOB, 'instance': '10.0.0.9:8080'}
REPLACED = {**READER, 'instance': '10.0.0.10:8080'}

#: How often the cases that wait out a copy's day are evaluated, whose series
#: change on these steps, but for the gap that one of them falls in.
COPY_CLOCK = _minutes(10)


def backup_sizes_family(group: Group) -> Iterator[Case]:
    """Copies a day apart: one empty copy ahead of one with files, two empty ones, and a copy whose files went unread.

    The claim that is empty from its first copy has its reader replaced as the
    second copy ends, and stays empty, with an unread one beside it.
    """
    empty, unread = group.rule('BackupEmpty'), group.rule('BackupFilesUnread')
    start, day = dt.timedelta(0), conventions.STANDARD.period
    # When the copy after an empty one has long ended.
    found = day + dt.timedelta(hours=2)

    def claim(name: str) -> dict[str, str]:
        return {'namespace': 'app', 'repository': name}

    def files(points: Mapping[dt.timedelta, Point], until: dt.timedelta) -> Series:
        return series(CLAIM_FILES, {**claim('data'), **READER}, points, until)

    def fires(rule: Rule, name: str) -> list[Alert]:
        return [Alert(rule, claim(name), f'app/{name}')]

    yield Case(
        "a claim's first copy is empty, and the next holds files",
        [files({start: 0, day: 9}, found)],
        [Check(at, empty['alert']) for at in (COPY_CLOCK, day - COPY_CLOCK, day + COPY_CLOCK, found)],
        evaluation=COPY_CLOCK,
    )
    shrunk, emptied = _minutes(10), _minutes(20)
    filled = emptied + 2 * day
    until = filled + COPY_CLOCK
    yield Case(
        'a copy holds a hundred files, the next one, the next two none, and the last one again',
        [files({start: 100, shrunk: 1, emptied: 0, filled: 1}, until)],
        [
            Check(emptied + day, empty['alert']),
            Check(emptied + found, empty['alert'], fires(empty, 'data')),
            Check(filled - COPY_CLOCK, empty['alert'], fires(empty, 'data')),
            Check(until, empty['alert']),
        ],
        evaluation=COPY_CLOCK,
    )
    failed, read = _minutes(10), _minutes(30)
    yield Case(
        'a sync succeeds and the reader reads no files off it, and the next is read',
        [
            files({start: 9, failed: STALE, read: 9}, read + MARGIN),
            series(CLAIM_UNREAD, {**claim('data'), **READER}, {start: 0, failed: 1, read: 0}, read + MARGIN),
        ],
        [
            Check(failed - MARGIN, unread['alert']),
            Check(failed + MARGIN, unread['alert'], fires(unread, 'data')),
            Check(read + MARGIN, unread['alert']),
        ],
    )

    def replaced(gone: dt.timedelta, until: dt.timedelta) -> list[Series]:
        """A claim empty and another unread, whose reader leaves at `gone` and is replaced `RESTART` after."""
        return [
            one
            for metric, name, value in ((CLAIM_FILES, 'empty', 0), (CLAIM_UNREAD, 'unread', 1))
            for one in (
                series(metric, {**claim(name), **READER}, {start: value, gone: STALE}, until),
                series(metric, {**claim(name), **REPLACED}, {gone + RESTART: value}, until),
            )
        ]

    # An evaluation falls one scrape ahead of the gap's end, and would end the wait of a rule that found nothing at it.
    yield Case(
        "a claim is empty from its first copy, across a gap in the reader's series, its pod replaced",
        replaced(day - RESTART + SCRAPE_INTERVAL, found),
        [Check(day, empty['alert']), Check(found, empty['alert'], fires(empty, 'empty'))],
        evaluation=COPY_CLOCK,
    )
    gone = _minutes(10)
    back = gone + RESTART
    yield Case(
        "a claim is unread, across a gap in the reader's series, its pod replaced",
        replaced(gone, back + 2 * MARGIN),
        [
            Check(at, unread['alert'], fires(unread, 'unread'))
            for at in (gone, gone + MARGIN, back - SCRAPE_INTERVAL, back, back + 2 * MARGIN)
        ],
    )


# -- certificates -------------------------------------------------------------------

#: The labels kube-state-metrics gives each series it publishes off a
#: cert-manager certificate, beside those of its configuration
#: (`components.monitoring.custom_resources.CERTIFICATE`).
CERTIFICATE = {
    'customresource_group': 'cert-manager.io',
    'customresource_version': 'v1',
    KIND_LABEL: 'Certificate',
}

#: How far ahead of a renewal a renewed certificate's next one falls.
RENEWAL_AHEAD = dt.timedelta(days=60)


def _certificate(
    name: str,
    until: dt.timedelta,
    *,
    renewal: Mapping[dt.timedelta, float],
    ready: Mapping[dt.timedelta, tuple[bool, dt.timedelta]],
    stops: dt.timedelta | None = None,
    publisher: Labels = KSM,
) -> list[Series]:
    """kube-state-metrics' series for the certificate `name`, in the namespace `gateways`, as `publisher` scrapes it.

    `renewal` is its renewal time from each of its times on, and none before
    the first: a certificate not yet issued has none, and no series of it. `ready` is its `Ready`
    condition from each of its times on: its status, and the time that status
    began, written as an offset from `T0`. Where `stops` is given, each series
    gets a stale marker there and no sample after it.
    """
    labels = {'namespace': 'gateways', 'name': name, **CERTIFICATE, **publisher}
    published: list[tuple[str, dict[dt.timedelta, Point]]] = [
        (CERTIFICATE_RENEWAL_TIME, dict[dt.timedelta, Point](renewal)),
        (CERTIFICATE_READY, {at: float(status) for at, (status, _) in ready.items()}),
        (CERTIFICATE_READY_TRANSITION_TIME, {at: timestamp(since) for at, (_, since) in ready.items()}),
    ]
    published = [(metric, points) for metric, points in published if points]
    if stops is not None:
        for _, points in published:
            points[stops] = STALE
    return [series(metric, labels, points, until) for metric, points in published]


def _across_a_move(metric: str, labels: Labels, value: float, moves: dt.timedelta, until: dt.timedelta) -> list[Series]:
    """One series of kube-state-metrics at `value` throughout, as it reads when kube-state-metrics moves to a new pod.

    The old pod's series ends at `moves` with a stale marker, and the new
    pod's starts a `RESTART` later.
    """
    return [
        series(metric, {**KSM, **labels}, {dt.timedelta(0): value, moves: STALE}, until),
        series(metric, {**MOVED, **labels}, {moves + RESTART: value}, until),
    ]


def volumes(group: Group) -> Iterator[Case]:
    """Claims that wait and claims that fill, beside ones that do so without fault, and each node's thin pool."""
    yield _claims_pending(group.rule('ClaimPending'))
    yield _claims_filling(group.rule('ClaimFilling'))
    yield _pools_filling(group.rule('PoolFilling', space='data'), group.rule('PoolFilling', space='metadata'))
    yield _pools_missing(group.rule('PoolMissing'))
    yield _pools_unread(group.rule('PoolMissing'))


def _claims_pending(pending: Rule) -> Case:
    """A claim a pending pod mounts, one no pod mounts, one only a finished pod mounts, and a bound one whose pod waits.

    The finished pod is a Job's, whose claim was made again under the name the
    pod still holds, so nothing waits on the claim. kube-state-metrics moves to
    a new pod while the alert is held, and again while it fires, and neither
    moves it.
    """
    hold = _pending(pending)
    start, moves, until = dt.timedelta(0), hold / 2, hold + _minutes(30)
    claims = {'waited-for': 1, 'unclaimed': 1, 'outlived': 1, 'bound': 0}
    read: list[Series] = []
    for claim, is_pending in claims.items():
        named = {'namespace': 'blog', 'persistentvolumeclaim': claim}
        read += _across_a_move(
            'kube_persistentvolumeclaim_status_phase', {**named, 'phase': 'Pending'}, is_pending, moves, until
        )
        if claim != 'unclaimed':
            pod = {'namespace': 'blog', 'pod': f'{claim}-0'}
            mounted = {**pod, 'persistentvolumeclaim': claim, 'volume': 'data'}
            read += _across_a_move('kube_pod_spec_volumes_persistentvolumeclaims_info', mounted, 1, moves, until)
            waits = 0 if claim == 'outlived' else 1
            read += _across_a_move('kube_pod_status_phase', {**pod, 'phase': 'Pending'}, waits, moves, until)
    waiting = Alert(pending, {'namespace': 'blog', 'persistentvolumeclaim': 'waited-for'}, subject='blog/waited-for')
    return Case(
        'ClaimPending: a claim a pending pod mounts, beside one no pod mounts and one a finished pod mounts',
        read,
        [
            Check(start + hold - MARGIN, pending['alert']),
            Check(start + hold + MARGIN, pending['alert'], [waiting]),
            Check(until, pending['alert'], [waiting]),
        ],
    )


def _claims_filling(filling: Rule) -> Case:
    """A full claim of `local`, a half-full one, and a claim on a node volume, whose dataset is sized to fill its disk."""
    hold = _pending(filling)
    start, until = dt.timedelta(0), hold + _minutes(10)
    read: list[Series] = []
    for claim, storage_class, used in (
        ('full', conventions.SC_LOCAL, 90),
        ('half-full', conventions.SC_LOCAL, 50),
        ('a-dataset', conventions.SC_NODE_VOLUME, 90),
    ):
        named = {'namespace': 'blog', 'persistentvolumeclaim': claim}
        kubelet = {JOB_LABEL: KUBELET_JOB, 'node': CONTROL, **named}
        read += [
            series('kubelet_volume_stats_used_bytes', kubelet, {start: used}, until),
            series('kubelet_volume_stats_capacity_bytes', kubelet, {start: 100}, until),
            *_across_a_move(
                'kube_persistentvolumeclaim_info', {**named, 'storageclass': storage_class}, 1, hold / 3, until
            ),
        ]
    full = Alert(
        filling,
        {'namespace': 'blog', 'persistentvolumeclaim': 'full'},
        subject='blog/full',
        reading='已用 90%',
    )
    return Case(
        'ClaimFilling: a claim of `local`, beside one on a full node volume',
        read,
        [Check(hold - MARGIN, filling['alert']), Check(hold + MARGIN, filling['alert'], [full])],
    )


def _pools_filling(data: Rule, metadata: Rule) -> Case:
    """One node's pool filling in its data, another's in its metadata, and neither in the space the other fills."""
    hold = _pending(data)
    start, until = dt.timedelta(0), hold + _minutes(10)
    first, second = conventions.CLOUD_NODES[:2]
    read = [
        series(metric, {JOB_LABEL: TOPOLVM_NODE_JOB, 'node': node}, {start: percent}, until)
        for node, metric, percent in (
            (first, POOL_DATA_PERCENT, 95.5),
            (first, POOL_METADATA_PERCENT, 40),
            (second, POOL_DATA_PERCENT, 60),
            (second, POOL_METADATA_PERCENT, 80),
        )
    ]
    return Case(
        'PoolFilling: each of the two spaces on a node of its own',
        read,
        [
            Check(hold - MARGIN, data['alert']),
            Check(
                hold + MARGIN,
                data['alert'],
                [
                    Alert(
                        data,
                        {'node': first},
                        subject=first,
                        reading='已用 95.5%，上限 90%',
                    ),
                    Alert(
                        metadata,
                        {'node': second},
                        subject=second,
                        reading='已用 80%，上限 75%',
                    ),
                ],
            ),
        ],
    )


def _pools_missing(missing: Rule) -> Case:
    """A node with no pool, one whose pool's figures stand still, one read as it should be, and one whose driver is down.

    The driver patches its `Node` at each reading of the pool, every ten
    minutes, and the node `standing` takes no reading after its first while
    its driver goes on with its other requests.
    """
    hold, reading = _pending(missing), _minutes(10)
    start, stops = dt.timedelta(0), reading
    until = stops + POOL_READ_WINDOW + hold + _minutes(10)
    every = {reading * n: 1.0 + n for n in range(until // reading + 1)}

    def driver(metric: str, node: str, points: Mapping[dt.timedelta, float], **labels: str) -> Series:
        return series(metric, {JOB_LABEL: TOPOLVM_NODE_JOB, 'node': node, **labels}, points, until)

    read = [
        *(driver('up', node, {start: 1}) for node in ('poolless', 'standing', 'read')),
        driver('up', 'down', {start: 0}),
        *(driver(POOL_SIZE, node, {start: 2**30}) for node in ('standing', 'read')),
        *(driver(DRIVER_REQUESTS, node, every, method='PATCH') for node in ('poolless', 'read')),
        driver(DRIVER_REQUESTS, 'standing', {at: n for at, n in every.items() if at <= stops}, method='PATCH'),
        driver(DRIVER_REQUESTS, 'standing', every, method='GET'),
    ]
    poolless, standing = (Alert(missing, {'node': node}, subject=node) for node in ('poolless', 'standing'))
    stood = stops + POOL_READ_WINDOW + hold
    return Case(
        'PoolMissing: a node with no thin pool, and one whose driver reads its pool no more',
        read,
        [
            Check(hold - MARGIN, missing['alert']),
            Check(hold + MARGIN, missing['alert'], [poolless]),
            Check(stood - 2 * MARGIN, missing['alert'], [poolless]),
            Check(stood + 2 * MARGIN, missing['alert'], [poolless, standing]),
        ],
    )


def _pools_unread(missing: Rule) -> Case:
    """A node whose driver reads its pool no more, as its scrapes fail for longer than the window, beside a node read as it should be.

    The driver goes on serving its count of requests, which stands, so the
    alert's hold starts as the node is scraped again.
    """
    hold, reading = _pending(missing), _minutes(10)
    start, stops = dt.timedelta(0), 2 * reading
    unread = stops + reading
    read_again = unread + POOL_READ_WINDOW + reading
    until = read_again + hold + reading

    def driver(metric: str, node: str, points: Mapping[dt.timedelta, Point], **labels: str) -> Series:
        target = {JOB_LABEL: TOPOLVM_NODE_JOB, 'node': node, 'instance': f'{node}:8080'}
        return series(metric, {**target, **labels}, points, until)

    def served(value: float) -> dict[dt.timedelta, Point]:
        return {start: value, unread: STALE, read_again: value}

    every: dict[dt.timedelta, Point] = {reading * n: 1.0 + n for n in range(until // reading + 1)}
    listed: dict[dt.timedelta, Point] = {at: n for at, n in every.items() if at <= stops}
    return Case(
        'PoolMissing: a driver that reads its pool no more, on a node whose scrapes then fail for a while',
        [
            driver('up', 'standing', {start: 1, unread: 0, read_again: 1}),
            driver(POOL_SIZE, 'standing', served(2**30)),
            driver(DRIVER_REQUESTS, 'standing', {**listed, unread: STALE, read_again: listed[stops]}, method='PATCH'),
            driver('up', 'read', {start: 1}),
            driver(POOL_SIZE, 'read', {start: 2**30}),
            driver(DRIVER_REQUESTS, 'read', every, method='PATCH'),
        ],
        [
            Check(read_again + hold - MARGIN, missing['alert']),
            Check(
                read_again + hold + 2 * MARGIN,
                missing['alert'],
                [Alert(missing, {'node': 'standing'}, subject='standing')],
            ),
        ],
    )


def certificates(group: Group) -> Iterator[Case]:
    """A certificate past its renewal time and one not ready, each crossing its threshold both ways; and a restart.

    Each threshold lies `crosses` into its case: the renewal time, and the
    time the condition turned, are written that far short of the grace and of
    the bound before the case starts, so a case of minutes holds a threshold
    of a day. A renewal moves the renewal time ahead, and an issuance turns the
    condition ready, each clearing the alert at the scrape that publishes it.
    Beside each, a certificate ahead of its renewal whose condition turned
    ready long ago is silent. A restart of kube-state-metrics that moves it to
    a new pod leaves both alerts firing through the gap in its series.
    """
    rule = group.rule('CertificateRenewalOverdue')
    alert = rule['alert']
    start = dt.timedelta(0)
    crosses = _minutes(10)
    until = _minutes(30)
    overdue = timestamp(crosses - CERTIFICATE_RENEWAL_GRACE)
    ready = {start: (True, -RENEWAL_AHEAD)}
    stuck = {start: (False, crosses - CERTIFICATE_NOT_READY_BOUND)}

    def kept(name: str, at: dt.timedelta) -> Alert:
        """The certificate's alert at `at`, past its threshold since `crosses`, the grace or the bound it crosses after."""
        bound = CERTIFICATE_RENEWAL_GRACE if name == 'overdue' else CERTIFICATE_NOT_READY_BOUND
        return Alert(
            rule, {'namespace': 'gateways', 'name': name}, f'gateways/{name}', f'已 {humanized(at - crosses + bound)}'
        )

    healthy = _certificate('healthy', until, renewal={start: timestamp(RENEWAL_AHEAD)}, ready=ready)
    renewed = _minutes(20)
    yield Case(
        'a certificate stays past its renewal time, and is then renewed',
        [
            *healthy,
            *_certificate(
                'overdue', until, renewal={start: overdue, renewed: timestamp(renewed + RENEWAL_AHEAD)}, ready=ready
            ),
        ],
        [
            Check(crosses - MARGIN, alert),
            Check(crosses + MARGIN, alert, [kept('overdue', crosses + MARGIN)]),
            Check(renewed - MARGIN, alert, [kept('overdue', renewed - MARGIN)]),
            Check(renewed + MARGIN, alert),
        ],
    )
    issued = _minutes(20)
    yield Case(
        'a certificate never issued stays not ready, and is then issued',
        [
            *healthy,
            *_certificate(
                'unissued',
                until,
                renewal={issued: timestamp(issued + RENEWAL_AHEAD)},
                ready={**stuck, issued: (True, issued)},
            ),
        ],
        [
            Check(crosses - MARGIN, alert),
            Check(crosses + MARGIN, alert, [kept('unissued', crosses + MARGIN)]),
            Check(issued - MARGIN, alert, [kept('unissued', issued - MARGIN)]),
            Check(issued + MARGIN, alert),
        ],
    )
    restarts = crosses + _minutes(5)
    back = restarts + RESTART
    yield Case(
        'kube-state-metrics moves to a new pod while one certificate is overdue and another not ready',
        [
            *healthy,
            *_certificate('overdue', until, renewal={start: overdue}, ready=ready, stops=restarts),
            *_certificate('unissued', until, renewal={}, ready=stuck, stops=restarts),
            *_certificate('overdue', until, renewal={back: overdue}, ready={back: ready[start]}, publisher=MOVED),
            *_certificate('unissued', until, renewal={}, ready={back: stuck[start]}, publisher=MOVED),
        ],
        [
            Check(at, alert, [kept('overdue', at), kept('unissued', at)])
            for k in range((RESTART + 2 * SCRAPE_INTERVAL) // EVALUATION_INTERVAL + 1)
            for at in (restarts + EVALUATION_INTERVAL * k,)
        ],
    )


# -- metrics-store ------------------------------------------------------------------


def metrics_store(group: Group) -> Iterator[Case]:
    """The rows a store ignores, and the rules whose evaluation fails."""
    yield from _ignored_rows(group)
    yield from _failed_evaluations(group)


def _ignored_rows(group: Group) -> Iterator[Case]:
    """A store's count of ignored rows, steady and rising, inside the rule's window and after it.

    A job's ignored rows are one alert per reason whatever reports them: a
    restart of the store leaves its count under a new `instance` and `pod`,
    beside the old.
    """
    rule = group.rule('MetricsDropped')
    metric = 'vm_rows_ignored_total'
    identity = {'reason': 'too_many_labels', JOB_LABEL: 'vmsingle-history'}
    labels = {**identity, 'instance': '10.0.0.5:8428', 'pod': 'vmsingle-history-0'}

    def ignoring(rows: int) -> Alert:
        subject = f'{identity[JOB_LABEL]}（{identity["reason"]}）'
        return Alert(rule, identity, subject, count=rows)

    # A case's start is the series' first sample, which `increase` reads as a
    # rise from nothing, so each check looks at a window that starts after it.
    window = _minutes(30)
    ignored = window + _minutes(10)
    until = ignored + window + _minutes(10)
    yield Case(
        'the count holds steady',
        [series(metric, labels, {dt.timedelta(0): 5}, until)],
        [Check(ignored, rule['alert']), Check(until, rule['alert'])],
    )
    yield Case(
        'a row ignored',
        [series(metric, labels, {dt.timedelta(0): 5, ignored: 6}, until)],
        [
            Check(ignored - MARGIN, rule['alert']),
            Check(ignored + MARGIN, rule['alert'], [ignoring(1)]),
            Check(ignored + window - MARGIN, rule['alert'], [ignoring(1)]),
            Check(ignored + window + MARGIN, rule['alert']),
        ],
    )
    restarted = {**identity, 'instance': '10.0.0.6:8428', 'pod': 'vmsingle-history-1'}
    yield Case(
        'a row ignored before the store restarts and after',
        [
            series(metric, labels, {dt.timedelta(0): 5, ignored: 6}, until),
            series(metric, restarted, {dt.timedelta(0): 5, ignored: 6}, until),
        ],
        [Check(ignored + MARGIN, rule['alert'], [ignoring(2)])],
    )
    unread = _minutes(10)
    read_again = unread + window + _minutes(10)
    target = {key: labels[key] for key in (JOB_LABEL, 'instance', 'pod')}
    yield Case(
        'rows ignored before the scrapes of the store fail for a while',
        [
            series('up', target, {dt.timedelta(0): 1, unread: 0, read_again: 1}, until),
            series(metric, labels, {dt.timedelta(0): 5, unread: STALE, read_again: 5}, until),
        ],
        [Check(read_again + MARGIN, rule['alert'])],
    )


#: How many rounds a group is evaluated in between two scrapes of vmalert.
ROUNDS_A_SCRAPE = SCRAPE_INTERVAL / EVALUATION_INTERVAL

#: vmalert's series as its scrape writes them, from the pod it runs in and from the one that replaces it.
VMALERT = {JOB_LABEL: 'vmalert', 'instance': '10.0.0.9:8080'}
VMALERT_MOVED = {**VMALERT, 'instance': '10.0.0.10:8080'}


@dataclass(frozen=True)
class Watched:
    """A rule of a group vmalert evaluates, as vmalert labels its counts."""

    name: str
    id: str = '1'
    label: Literal['alertname', 'recording'] = 'alertname'
    group: str = 'backup-freshness'

    @property
    def of_group(self) -> Labels:
        return {'group': self.group, 'file': '/etc/vmalert/config/rules.yaml'}

    def failed(self, words: str, pod: Labels = VMALERT) -> Series:
        """The rule's count of failed evaluations, as `pod` publishes it."""
        kind = {'alertname': 'alerting', 'recording': 'recording'}[self.label]
        labels = {**pod, **self.of_group, self.label: self.name, 'id': self.id}
        return Series(f'vmalert_{kind}_rules_errors_total', labels, words)

    def rounds(self, words: str, pod: Labels = VMALERT) -> Series:
        """Its group's count of rounds, as `pod` publishes it."""
        return Series('vmalert_iteration_total', {**pod, **self.of_group}, words)

    def firing(self, rule: Rule, minutes: int) -> Alert:
        """The alert on it once it was failing at `minutes` of the rule's span."""
        return Alert(rule, {'rule': self.name, 'group': self.group}, f'{self.name}（{self.group}）', count=minutes)


def _rising(*spans: tuple[dt.timedelta, float], first: float = 0) -> str:
    """A count that opens at `first` and rises by each slope a scrape over its span, one span after another."""
    words, value = [_number(first)], first
    for length, slope in spans:
        steps = length // SCRAPE_INTERVAL
        words.append(f'{_number(value + slope)}+{_number(slope)}x{steps - 1}')
        value += slope * steps
    return ' '.join(words)


#: How far behind a rule's first failure the first minute lies at which it counts as failing, where every round
#: fails: half of the ten minutes of rounds that failure is counted over.
FAILING_AFTER = _minutes(5)


def _minutes_between(start: dt.timedelta, end: dt.timedelta) -> list[dt.timedelta]:
    return [start + _minutes(step) for step in range((end - start) // _minutes(1) + 1)]


def _failed_evaluations(group: Group) -> Iterator[Case]:
    """A rule that fails once, now and again and for good, across a restart of vmalert and to its removal; and as many rules as share an alert, in outages of the store and one short of it.

    vmalert counts each failure and each round of a group, and starts both
    counts again at 0, under another `instance`, where it restarts.
    """
    rule, common = group.rule(RULE_EVALUATION_FAILING.alert), group.rule(MANY_RULES_FAILING.alert)
    name, many = rule['alert'], common['alert']
    every = ROUNDS_A_SCRAPE
    # A scrape and an evaluation late at each end, at most.
    slack = 2 * MARGIN
    zero, fails, until = _minutes(0), _minutes(15), _minutes(90)
    stale, twin = Watched('BackupStale'), Watched('BackupStale', id='2')
    recording = Watched('kluster:etcd_wal_fsyncs_over_1s:5m', label='recording', group='etcd')

    def quiet(alert: str, start: dt.timedelta, end: dt.timedelta) -> list[Check]:
        return [Check(at, alert) for at in _minutes_between(start, end)]

    def neither(start: dt.timedelta) -> list[Check]:
        return [*quiet(name, start, until), *quiet(many, start, until)]

    def failing(count: int) -> Alert:
        return Alert(common, count=count)

    # As many rules as one alert stands for, in two groups, which an outage of the store fails alike.
    everywhere = [Watched(f'Rule{number}', id=f'{number}', group='AB'[number % 2]) for number in range(MANY_RULES)]

    def alike(failed: str, rounds: str) -> list[Series]:
        return [*(one.failed(failed) for one in everywhere), *(one.rounds(rounds) for one in everywhere[:2])]

    yield Case(
        'one evaluation of every rule fails',
        alike(values({zero: 0, fails: 1}, until, SCRAPE_INTERVAL), _rising((until, every))),
        neither(fails),
    )
    yield Case(
        'the first evaluation of every rule after vmalert starts fails',
        alike(values({zero: 1}, until, SCRAPE_INTERVAL), _rising((until, every), first=1)),
        neither(zero),
    )
    # An outage fails every evaluation of every rule, and the counts of it reach the store as it is back.
    short, long = _minutes(MANY_RULES_MINUTES - 2), _minutes(RULE_FAILING_MINUTES + 5)
    yield Case(
        'the store is away once, for fewer minutes than raise an alert',
        alike(_rising((fails, 0), (short, every), (until - fails - short, 0)), _rising((until, every))),
        neither(fails),
    )
    once = fails + long + FAILING_AFTER + MANY_RULES_SPAN
    yield Case(
        'the store is away once, for longer',
        alike(_rising((fails, 0), (long, every), (once - fails - long, 0)), _rising((once, every))),
        [
            *quiet(name, fails, once),
            Check(fails + long + slack, many, [failing(MANY_RULES)]),
            Check(once - MARGIN, many),
        ],
    )
    # Every round of the gap failed and no scrape saw one: a step of each count as the gap ends.
    away = _minutes(8) // EVALUATION_INTERVAL
    before, gap = fails // SCRAPE_INTERVAL, _minutes(8) // SCRAPE_INTERVAL
    after = until // SCRAPE_INTERVAL - before - gap
    yield Case(
        'the store and vmagent are away once',
        alike(
            f'0x{before} _x{gap} {away}x{after}',
            f'0+{_number(every)}x{before} _x{gap} {_number(every * before + away)}+{_number(every)}x{after}',
        ),
        neither(fails),
    )
    # As many old failures as `increase` still reads as growth from 0 at a first sample.
    old, unread = 9, _minutes(20) // SCRAPE_INTERVAL
    after = until // SCRAPE_INTERVAL - before - unread
    yield Case(
        "a few failures from before a long gap in vmalert's scrapes",
        alike(
            f'{old}x{before} _x{unread} {old}x{after}',
            f'0+{_number(every)}x{before} _x{unread} {_number(every * (before + unread))}+{_number(every)}x{after}',
        ),
        neither(fails),
    )
    yield Case(
        'two rules of one name each fail at a third of the evaluations',
        [
            *(one.failed(_rising((until, every / 3))) for one in (stale, twin)),
            stale.rounds(_rising((until, every))),
        ],
        neither(zero),
    )
    fires = FAILING_AFTER + _minutes(RULE_FAILING_MINUTES)
    span = int(RULE_FAILING_SPAN / _minutes(1))
    repaired = fails + fires + RULE_FAILING_SPAN / 2 + slack
    yield Case(
        'every evaluation fails until the rule is repaired',
        [
            stale.failed(_rising((fails, 0), (repaired - fails, every)) + f' {STALE}'),
            twin.failed(f'_x{repaired // SCRAPE_INTERVAL} 0+0x60'),
            stale.rounds(_rising((until, every))),
        ],
        [
            *quiet(name, fails, fails + fires - slack),
            Check(repaired, name, [stale.firing(rule, span)]),
            Check(repaired + FAILING_AFTER + RULE_FAILING_SPAN / 2 + slack, name),
            *quiet(many, fails, until),
        ],
        alone=[Alone(fails + fires + slack, (name, many))],
    )
    # Two evaluations in three fail, which reach half of the window's rounds later than every one does.
    twice = every * 2 / 3
    restarts = fails + _minutes(10)
    gone = restarts // SCRAPE_INTERVAL
    removed = fails + fires + RULE_FAILING_SPAN / 2 + 2 * slack
    yield Case(
        'a recording rule fails at most evaluations across a restart of vmalert, until its group is removed',
        [
            recording.failed(_rising((fails, 0), (restarts - fails, twice)) + f' {STALE}'),
            recording.rounds(_rising((restarts, every)) + f' {STALE}'),
            recording.failed(f'_x{gone} ' + _rising((removed - restarts, twice)) + f' {STALE}', VMALERT_MOVED),
            recording.rounds(f'_x{gone} ' + _rising((removed - restarts, every)) + f' {STALE}', VMALERT_MOVED),
        ],
        [
            *quiet(name, fails, fails + fires - slack),
            Check(removed, name, [recording.firing(rule, span)]),
            Check(removed + RULE_FAILING_SPAN, name),
            *quiet(many, fails, until),
        ],
    )
    # Five minutes away and one back, over and over.
    outages = 9
    ended = fails + outages * _minutes(6)
    over = ended + FAILING_AFTER + MANY_RULES_SPAN
    yield Case(
        'the store goes away again and again',
        alike(
            _rising((fails, 0), *[(_minutes(5), every), (_minutes(1), 0)] * outages, (over - ended, 0)),
            _rising((over, every)),
        ),
        [
            *quiet(name, fails, over),
            *quiet(many, fails, fails + FAILING_AFTER + _minutes(MANY_RULES_MINUTES) - slack),
            *(
                Check(at, many, [failing(MANY_RULES)])
                for at in _minutes_between(fails + fires + slack, ended + _minutes(20))
            ),
            Check(over - MARGIN, many),
        ],
    )
    # Eight minutes away in every half hour, of which no one outage raises an alert, and two do.
    outages, away_for, apart = 5, _minutes(8), _minutes(30)
    ended = fails + outages * apart
    yield Case(
        'the store goes away every half hour',
        alike(
            _rising((fails, 0), *[(away_for, every), (apart - away_for, 0)] * outages),
            _rising((ended, every)),
        ),
        [
            *quiet(name, fails, ended),
            *quiet(many, fails, fails + apart),
            *(Check(at, many, [failing(MANY_RULES)]) for at in _minutes_between(fails + apart + 2 * away_for, ended)),
        ],
    )
    # All but one of as many rules as share an alert are broken, and the last fails for ten minutes in twenty.
    *broken, turning = everywhere
    turns = 4
    joined, settled = fails + _minutes(45), fails + turns * _minutes(20)
    end = settled + _minutes(75)
    yield Case(
        'the number of the rules that fail crosses the bound and back',
        [
            *(one.failed(_rising((fails, 0), (end - fails, every))) for one in broken),
            turning.failed(
                _rising((fails, 0), *[(_minutes(10), every), (_minutes(10), 0)] * turns, (end - settled, 0))
            ),
            *(one.rounds(_rising((end, every))) for one in everywhere[:2]),
        ],
        [
            *quiet(name, joined, settled),
            *(Check(at, many, [failing(MANY_RULES)]) for at in _minutes_between(joined, settled)),
            Check(end - MARGIN, name, [one.firing(rule, span) for one in broken]),
            Check(end - MARGIN, many),
        ],
        alone=[Alone(at, (name, many)) for at in _minutes_between(fails + fires + slack, end - MARGIN)],
    )


# -- log-store ----------------------------------------------------------------------


#: An agent's series, as its scrape writes them on the worker, and the store's.
LOG_AGENT = {JOB_LABEL: LOG_AGENT_JOB, 'node': 'worker', 'instance': '10.0.0.7:9429', 'pod': 'vlagent-logs-a'}
LOG_STORE = {JOB_LABEL: LOG_STORE_JOB, 'instance': '10.0.0.8:9428', 'pod': 'vlsingle-logs-0'}


def log_store(group: Group) -> Iterator[Case]:
    """Each count of lost lines an agent or the store keeps, steady and rising, inside the rule's window and after it.

    One alert per job, node and cause, whatever reports it: an agent's
    restart leaves its counts under a new `instance` and `pod`, beside the
    old. A row the store was asked to parse and not store is no loss.
    """
    rule = group.rule('LogsDropped')
    name = rule['alert']
    # As in `metrics_store`: each check looks at a window that starts after
    # the series' first sample, which `increase` reads as a rise from nothing.
    window = _minutes(30)
    lost = window + _minutes(10)
    until = lost + window + _minutes(10)
    rows = 'vl_rows_dropped_total'
    counts = [
        # Each count, by the labels its series carry and the alert it raises.
        (rows, {**LOG_AGENT, 'reason': 'invalid_cri_line'}, {**LOG_STORE, 'reason': 'too_small_timestamp'}),
        ('vl_too_long_lines_skipped_total', LOG_AGENT, LOG_STORE),
        ('vm_persistentqueue_bytes_dropped_total', {**LOG_AGENT, 'path': '/var/lib/vlagent-data/q', 'name': 'q'}, None),
        ('vlagent_remotewrite_packets_dropped_total', {**LOG_AGENT, 'url': '1:secret-url'}, None),
    ]
    causes = {
        'vl_too_long_lines_skipped_total': 'too_long_line',
        'vm_persistentqueue_bytes_dropped_total': 'buffer_full',
        'vlagent_remotewrite_packets_dropped_total': 'refused',
    }

    def identity(labels: Labels, metric: str) -> dict[str, str]:
        kept = {key: labels[key] for key in (JOB_LABEL, 'node') if key in labels}
        return {**kept, 'reason': labels['reason'] if metric == rows else causes[metric]}

    def losing(labels: Labels, metric: str) -> Alert:
        kept = identity(labels, metric)
        where = f'@{kept["node"]}' if 'node' in kept else ''
        return Alert(rule, kept, f'{kept[JOB_LABEL]}{where}（{kept["reason"]}）', count=1)

    every = [(metric, labels) for metric, agent, store in counts for labels in (agent, store) if labels is not None]
    yield Case(
        'every count holds steady',
        [series(metric, labels, {dt.timedelta(0): 5}, until) for metric, labels in every],
        [Check(lost, name), Check(until, name)],
    )
    for metric, labels in every:
        yield Case(
            f'{labels[JOB_LABEL]} counts {metric} rising',
            [
                series(metric, labels, {dt.timedelta(0): 5, lost: 6}, until),
                *(series(other, at, {dt.timedelta(0): 5}, until) for other, at in every if at is not labels),
            ],
            [
                Check(lost - MARGIN, name),
                Check(lost + MARGIN, name, [losing(labels, metric)]),
                Check(lost + window - MARGIN, name, [losing(labels, metric)]),
                Check(lost + window + MARGIN, name),
            ],
        )
    debug = {**LOG_STORE, 'reason': 'debug'}
    yield Case(
        'the store parses rows it was asked not to store',
        [series(rows, debug, {dt.timedelta(0): 5, lost: 6}, until)],
        [Check(lost + MARGIN, name)],
    )
    restarted = {**LOG_AGENT, 'instance': '10.0.0.9:9429', 'pod': 'vlagent-logs-b'}
    buffer = 'vm_persistentqueue_bytes_dropped_total'
    queue = {'path': '/var/lib/vlagent-data/q', 'name': 'q'}
    elsewhere = {**LOG_AGENT, 'node': 'cp1', 'instance': '10.0.0.10:9429', 'pod': 'vlagent-logs-c'}
    yield Case(
        'an agent drops lines before it restarts and after, and another node drops lines',
        [
            series(buffer, {**LOG_AGENT, **queue}, {dt.timedelta(0): 5, lost: 6}, until),
            series(buffer, {**restarted, **queue}, {dt.timedelta(0): 5, lost: 6}, until),
            series(buffer, {**elsewhere, **queue}, {dt.timedelta(0): 5, lost: 6}, until),
        ],
        [
            Check(
                lost + MARGIN,
                name,
                [
                    replace(losing(LOG_AGENT, buffer), count=2),
                    losing(elsewhere, buffer),
                ],
            )
        ],
    )
    # The scrapes of the agents on the far side of the uplink fail for longer
    # than the window, while the worker's is read.
    unread = _minutes(10)
    read_again = unread + window + _minutes(10)
    unreadable = {'reason': 'invalid_cri_line'}
    joined = {**LOG_AGENT, 'node': 'cp2', 'instance': '10.0.0.11:9429', 'pod': 'vlagent-logs-d'}
    yield Case(
        'an agent loses lines before its scrapes fail for a while, and one first read as they succeed again has lost one',
        [
            series('up', LOG_AGENT, {dt.timedelta(0): 1}, until),
            series(rows, {**LOG_AGENT, **unreadable}, {dt.timedelta(0): 5}, until),
            series('up', elsewhere, {dt.timedelta(0): 1, unread: 0, read_again: 1}, until),
            series(rows, {**elsewhere, **unreadable}, {dt.timedelta(0): 5, unread: STALE, read_again: 5}, until),
            series('up', joined, {read_again: 1}, until),
            series(rows, {**joined, **unreadable}, {read_again: 1}, until),
        ],
        [Check(read_again + MARGIN, name, [losing({**joined, **unreadable}, rows)])],
    )


# -- scheduled-jobs -----------------------------------------------------------------


#: A monthly job, a database's restore drill as its component reads it: a row
#: of the family beside `SCHEDULED_JOBS`, so that the family's cases hold a
#: job of a month's period, the longest of the periods `CRON_PERIODS` reads a
#: cron line at (`tests/test_monitoring.py`). The program declares no rules
#: for it, and `groups` adds them to the family's group, rendered as the
#: program renders a row's.
MONTHLY = drill_job('a-namespace', 'a-database')

#: The family's rows, each with a case of its own.
SCHEDULED_ROWS: Sequence[ScheduledJob] = (*schedule.SCHEDULED_JOBS, MONTHLY)

#: How far to either side of a threshold a scheduled job's check looks, in
#: steps of its case's clock: past the step at which a series changes and the
#: one after it, at which the alert reading it may change instead.
MARGIN_STEPS = 2

#: How long after its scheduled time a run of a scheduled job succeeds where
#: it does, in steps of its case's clock: past a margin, so that the check a
#: margin ahead of a success lies after its run is scheduled.
RUN_STEPS = 3

#: The clock of the case every row has (`_beside_the_others`), which each row's
#: deadline is a whole number of steps of.
ROW_CLOCK = _minutes(1)

#: The row every scenario of the family runs on, kube-state-metrics' restarts
#: among them (`_scenarios`, `_restarted`). Every row's rules are one template
#: each, which reads a row's times and a gap in its series the same way
#: whatever the row's numbers are, so one row holds that reading for every
#: row. Its cases run at the evaluation interval, since a restart and the
#: bridge the rules read across one (`SERIES_BRIDGE`) are minutes long
#: whatever the row, and its period is an hour, which keeps them short there.
RESTARTED_ROW = schedule.OCI_METRICS_PULL


def _of_host(metric: str, points: Mapping[dt.timedelta, Point], until: dt.timedelta, **labels: str) -> Series:
    """A series the homelab host's exporter serves."""
    return series(metric, {JOB_LABEL: homelab_host.JOB, 'instance': '192.0.2.1:9109', **labels}, points, until)


def _root(devices: Mapping[str, Mapping[dt.timedelta, Point]], until: dt.timedelta) -> list[Series]:
    """The host's root filesystem, of 12000 bytes, with the unallocated of them under each name its device goes by; and another that has none left."""
    start = dt.timedelta(0)
    root, other = {'uuid': 'a'}, {'uuid': 'b'}
    unused, size = homelab_host.BTRFS_UNUSED, homelab_host.BTRFS_SIZE
    return [
        _of_host(homelab_host.BTRFS_INFO, {start: 1}, until, **root, label='ROOT'),
        _of_host(homelab_host.BTRFS_INFO, {start: 1}, until, **other, label='data'),
        _of_host(size, {start: 12000}, until, **other, device='sda1'),
        _of_host(unused, {start: 0}, until, **other, device='sda1'),
        *(
            each
            for device, points in devices.items()
            for each in (
                _of_host(unused, points, until, **root, device=device),
                _of_host(
                    size,
                    {at: STALE if left == STALE else 12000 for at, left in points.items()},
                    until,
                    **root,
                    device=device,
                ),
            )
        ),
    ]


def _falling(left: int, by: int, start: dt.timedelta, end: dt.timedelta) -> dict[dt.timedelta, Point]:
    """`left` bytes at `start`, and `by` fewer at each scrape up to `end`."""
    return {start + n * SCRAPE_INTERVAL: left - n * by for n in range((end - start) // SCRAPE_INTERVAL + 1)}


def _states(pool: str, state: Mapping[dt.timedelta, str | None], until: dt.timedelta) -> list[Series]:
    """A pool of the host in each state from its time on, by the states the scrape keeps; none of them for a pool that is not imported."""
    return [
        _of_host(
            homelab_host.POOL_STATE,
            {at: STALE if now is None else float(now == kept) for at, now in state.items()},
            until,
            zpool=pool,
            state=kept,
        )
        for kept in ('online', 'degraded')
    ]


def _written(points: Mapping[dt.timedelta, dt.timedelta | None], until: dt.timedelta, file: str) -> Series:
    """When a file the host's textfile collector serves was last written, from each time on; no sample from a `None` on."""
    return _of_host(
        homelab_host.TEXTFILE_TIME,
        {at: STALE if wrote is None else timestamp(wrote) for at, wrote in points.items()},
        until,
        file=file,
    )


def _on_its_clock(period: dt.timedelta, until: dt.timedelta) -> dict[dt.timedelta, dt.timedelta | None]:
    """A file written every `period` up to `until`."""
    return {n * period: n * period for n in range(until // period + 1)}


def host(group: Group) -> Iterator[Case]:
    """The homelab host: each fault at its threshold and just short of it, a reboot, and a host that does not answer."""
    yield from _host_root(group)
    yield from _host_pools(group)
    yield _host_faults(group)
    yield _host_rebooted(group)
    for textfile in homelab_host.TEXTFILES:
        yield from _host_textfile(group, textfile)
    yield _host_away(group)
    yield from _host_snapshots(group)
    yield _host_memory(group)
    yield _host_units(group)


def _host_root(group: Group) -> Iterator[Case]:
    """The root filesystem at rest and falling, over hours, each case evaluated once a minute: every time in it is a whole one."""
    filling, running_out = group.rule('HostRootDiskFilling'), group.rule('HostRootDiskRunningOut')
    hold = _pending(filling)
    start, rested = dt.timedelta(0), _minutes(8 * 60)
    yield Case(
        'the root filesystem stands under its margin, beside another that is full',
        _root({'nvme1n1p2': {start: 1080}}, rested),
        [
            Check(hold - MARGIN, filling['alert']),
            Check(hold + MARGIN, filling['alert'], [Alert(filling, reading='未分配 9%')]),
            Check(rested, running_out['alert']),
        ],
        evaluation=_minutes(1),
    )
    # Two bytes a scrape, which take the 1080 in four and a half hours. The
    # alert is out with three of them left, however long the filesystem stood.
    empty = rested + _minutes(270)
    yield Case(
        'the root filesystem falls towards nothing after hours at rest under its margin',
        _root({'nvme1n1p2': {start: 1080, **_falling(1080, 2, rested, empty)}}, empty),
        [
            Check(rested, running_out['alert']),
            Check(
                empty - _minutes(180),
                running_out['alert'],
                [Alert(running_out, reading='未分配 6%')],
            ),
        ],
        evaluation=_minutes(1),
    )
    # The device has another name after the reboot. The filesystem takes a
    # chunk of 27 bytes in its first minute, stands, and then loses three bytes
    # a scrape, which leave it nothing in three hours.
    back = rested + _minutes(2)
    falls, until = back + _minutes(10), back + _minutes(50)
    yield Case(
        "a reboot renames the root filesystem's device",
        _root(
            {
                'nvme1n1p2': {start: 1080, rested: STALE},
                'nvme0n1p2': {back: 1080, back + _minutes(1): 1053, **_falling(1053, 3, falls, until)},
            },
            until,
        ),
        [
            *(Check(at, running_out['alert']) for at in (back + _minutes(1), back + _minutes(2), falls)),
            Check(until, running_out['alert'], [Alert(running_out, reading='未分配 6.775%')]),
        ],
        evaluation=_minutes(1),
    )
    # 9000 bytes in an hour, which the rate alone would take to nothing within
    # the next, and which stop at a quarter of the device.
    yield Case(
        'a burst that stops above the margin',
        _root({'nvme1n1p2': {start: 12000, **_falling(12000, 75, _minutes(60), _minutes(120))}}, rested),
        [Check(_minutes(at), alert) for at in (110, 130, 300) for alert in (filling['alert'], running_out['alert'])],
        evaluation=_minutes(1),
    )


def _host_pools(group: Group) -> Iterator[Case]:
    degraded = group.rule('HostPoolDegraded')
    unavailable = {pool: group.rule('HostPoolUnavailable', zpool=pool) for pool in conventions.HOMELAB_HOST_POOLS}
    name = degraded['alert'], next(iter(unavailable.values()))['alert']
    hold = max(_pending(rule) for rule in unavailable.values())
    start, turns = dt.timedelta(0), _minutes(10)
    until = turns + hold + _minutes(10)
    up = _of_host('up', {start: 1}, until)
    first, *others = conventions.HOMELAB_HOST_POOLS
    yield Case(
        'a pool degraded, which serves all the same',
        [
            up,
            *(it for pool in others for it in _states(pool, {start: 'online'}, until)),
            *_states(first, {start: 'online', turns: 'degraded'}, until),
        ],
        [
            Check(turns - MARGIN, name[0]),
            Check(until, name[0], [Alert(degraded, {'zpool': first}, subject=first)]),
            Check(until, name[1]),
        ],
    )
    yield Case(
        'a pool gone, and the others neither online nor degraded',
        [
            up,
            *(it for pool in others for it in _states(pool, {start: 'online', turns: 'suspended'}, until)),
            *_states(first, {start: 'online', turns: None}, until),
        ],
        [
            Check(turns + hold - MARGIN, name[1]),
            Check(turns + hold + MARGIN, name[1], [Alert(rule, subject=pool) for pool, rule in unavailable.items()]),
            Check(until, name[0]),
        ],
    )


def _host_faults(group: Group) -> Case:
    """A drive that times out and another that does not, and a global OOM kill, each firing for the window it is read over."""
    stalled, killed = group.rule('HostDiskStalled'), group.rule('HostOutOfMemory')
    start, at = dt.timedelta(0), _minutes(10)
    until = at + HOST_FAULT_WINDOW + _minutes(10)
    drives = {'nvme0': 'one', 'nvme1': 'two'}
    return Case(
        'a drive timed out twice, and the host killed a process for memory once',
        [
            *(
                _of_host(homelab_host.NVME_INFO, {start: 1}, until, device=device, model='A Drive', serial=serial)
                for device, serial in drives.items()
            ),
            _of_host(homelab_host.NVME_TIMEOUTS, {start: 0}, until, device='nvme0'),
            _of_host(homelab_host.NVME_TIMEOUTS, {start: 0, at: 2}, until, device='nvme1'),
            _of_host(homelab_host.OOM_KILLS, {start: 0, at: 1}, until),
        ],
        [
            *(Check(at - MARGIN, rule['alert']) for rule in (stalled, killed)),
            Check(
                at + MARGIN,
                stalled['alert'],
                [
                    Alert(
                        stalled,
                        {'model': 'A Drive', 'serial': 'two'},
                        subject='A Drive two',
                        count=2,
                    )
                ],
            ),
            Check(at + MARGIN, killed['alert'], [Alert(killed, count=1)]),
            *(Check(at + HOST_FAULT_WINDOW + MARGIN, rule['alert']) for rule in (stalled, killed)),
        ],
    )


def _host_rebooted(group: Group) -> Case:
    """Counts of faults older than the window start again at 0 with a reboot, which is no new fault."""
    start, down = dt.timedelta(0), HOST_FAULT_WINDOW + _minutes(10)
    back = down + _minutes(5)
    until = back + _minutes(20)
    counts: dict[dt.timedelta, Point] = {start: 3, down: STALE, back: 0}
    return Case(
        'a reboot starts the counts again',
        [
            _of_host(homelab_host.NVME_INFO, {start: 1}, until, device='nvme0', model='A Drive', serial='one'),
            _of_host(homelab_host.NVME_TIMEOUTS, counts, until, device='nvme0'),
            _of_host(homelab_host.OOM_KILLS, counts, until),
        ],
        [
            Check(at, alert)
            for at in (down - MARGIN, back + MARGIN, until)
            for alert in ('HostDiskStalled', 'HostOutOfMemory')
        ],
    )


def _host_textfile(group: Group, textfile: homelab_host.Textfile) -> Iterator[Case]:
    """A file of the host's textfile collector: a run missed, a writer that stops, and a file the exporter never read."""
    rule = group.rule('HostTextfileStale', writer=textfile.writer)
    alert, period = rule['alert'], textfile.period
    allowed, hold = conventions.max_age(period), _pending(rule)
    start, stops = dt.timedelta(0), 20 * period
    until = stops + allowed + hold + _minutes(5)
    up = _of_host('up', {start: 1}, until)
    # Every other file the collector serves is written on its clock, whose
    # freshness stands in for none of this one's.
    others = [
        _written(_on_its_clock(it.period, until), until, it.path) for it in homelab_host.TEXTFILES if it != textfile
    ]
    others.append(_written({start: start}, until, '/run/a.prom'))
    late = _on_its_clock(period, until)
    del late[5 * period], late[6 * period]
    fires = [Alert(rule, subject=textfile.writer)]
    yield Case(
        f'{textfile.writer} misses two runs',
        [up, *others, _written(late, until, textfile.path)],
        [Check(at, alert) for at in (7 * period - MARGIN, 15 * period, until)],
    )
    yield Case(
        f'{textfile.writer} stops',
        [up, *others, _written(_on_its_clock(period, stops), until, textfile.path)],
        [Check(stops + allowed + hold - MARGIN, alert), Check(stops + allowed + hold + 2 * MARGIN, alert, fires)],
    )
    yield Case(
        f'{textfile.writer} wrote nothing the exporter could read',
        [up, *others],
        [Check(hold - MARGIN, alert), Check(hold + MARGIN, alert, fires)],
    )


def _host_away(group: Group) -> Case:
    """Every rule that reads the absence of a series, over a host that stopped answering."""
    names = 'HostTextfileStale', 'HostPoolUnavailable'
    rules = [rule for rule in group.rules if rule.get('alert') in names]
    start, stops = dt.timedelta(0), _minutes(20)
    until = (
        stops
        + max(conventions.max_age(it.period) for it in homelab_host.TEXTFILES)
        + max(_pending(rule) for rule in rules)
        + _minutes(5)
    )
    return Case(
        'the host does not answer',
        [
            _of_host('up', {start: 1, stops: 0}, until),
            *(
                _written({**_on_its_clock(it.period, stops - _minutes(1)), stops: None}, until, it.path)
                for it in homelab_host.TEXTFILES
            ),
            *(
                it
                for pool in conventions.HOMELAB_HOST_POOLS
                for it in _states(pool, {start: 'online', stops: None}, until)
            ),
        ],
        [Check(at, name) for at in (stops - MARGIN, until) for name in names],
    )


def _host_snapshots(group: Group) -> Iterator[Case]:
    """A dataset whose snapshots stop beside one that has a new one each day, and one that never had any."""
    rule = group.rule('HostSnapshotStale')
    allowed, daily = conventions.max_age(homelab_host.SNAPSHOT_PERIOD), homelab_host.SNAPSHOT_PERIOD
    start, before, after = dt.timedelta(0), allowed - MARGIN, allowed + MARGIN
    begins = before - MARGIN

    def taken(dataset: str, times: Sequence[dt.timedelta]) -> Series:
        labels = {JOB_LABEL: homelab_host.JOB, 'dataset': dataset}
        return _named(homelab_host.NEWEST_SNAPSHOT, labels, times, begins, after)

    stopped = Alert(
        rule,
        {'dataset': 'tank/stopped'},
        subject='tank/stopped',
        reading=f'最近一份是 {humanized(after)} 前的，允许 {chinese(allowed)}',
    )
    yield Case(
        "one dataset's snapshots stop, another's keep on",
        [taken('tank/stopped', [start]), taken('tank/daily', _every(daily, after))],
        [Check(before - begins, rule['alert']), Check(after - begins, rule['alert'], [stopped])],
    )
    yield Case(
        'a dataset with no snapshot',
        [_of_host(homelab_host.NEWEST_SNAPSHOT, {start: 0}, _minutes(5), dataset='tank/never')],
        [
            Check(
                _minutes(5),
                rule['alert'],
                [Alert(rule, {'dataset': 'tank/never'}, subject='tank/never', reading='一份快照也没有')],
            )
        ],
    )


def _host_memory(group: Group) -> Case:
    """Every task stalled for a twentieth of the time, then for a fifth of it."""
    rule = group.rule('HostMemoryPressure')
    rises, hold = _minutes(30), _pending(rule)
    until = rises + HOST_MEMORY_WINDOW + hold + _minutes(5)
    step = SCRAPE_INTERVAL.total_seconds()
    labels = {JOB_LABEL: homelab_host.JOB, 'instance': '192.0.2.1:9109'}
    return Case(
        'the host waits for memory',
        [counter(homelab_host.MEMORY_STALLED, labels, {dt.timedelta(0): step / 20, rises: step / 5}, until)],
        [
            Check(rises, rule['alert']),
            Check(rises + hold, rule['alert']),
            Check(until, rule['alert'], [Alert(rule, reading='20% 的时间在等内存')]),
        ],
    )


def _host_units(group: Group) -> Case:
    """A unit that stays failed, and one that a restart brings back inside the hold."""
    rule = group.rule('HostUnitFailed')
    start, fails, hold = dt.timedelta(0), _minutes(5), _pending(rule)
    until = fails + hold + _minutes(5)
    states = {'broken.service': {start: 0, fails: 1}, 'restarted.service': {start: 0, fails: 1, fails + hold / 2: 0}}
    return Case(
        'a unit fails and stays so',
        [
            _of_host(homelab_host.UNIT_STATE, points, until, name=unit, state='failed')
            for unit, points in states.items()
        ],
        [
            Check(fails + hold - MARGIN, rule['alert']),
            Check(
                fails + hold + MARGIN,
                rule['alert'],
                [Alert(rule, {'name': 'broken.service'}, subject='broken.service')],
            ),
        ],
    )


def _job_alert(
    rule: Rule, job: ScheduledJob, at: dt.timedelta, since: dt.timedelta, begins: dt.timedelta = dt.timedelta(0)
) -> Alert:
    """The row's alert of `rule` firing at `at`, naming its CronJob by its namespace and name, in a case from `begins` on.

    `since` is what the reading counts from: for the stale alert its last
    success, or its creation where it has none; for the failed one the run
    scheduled after that success.
    """
    kept = {'namespace': job.namespace, 'cronjob': job.cronjob}
    if rule['alert'].endswith('Stale'):
        reading = f'已 {humanized(at - since)} 没成功，允许 {chinese(conventions.max_age(job.period))}'
    else:
        scheduled = dt.datetime.fromtimestamp(timestamp(since - begins), dt.UTC)
        reading = f'{scheduled:%Y-%m-%d %H:%M} UTC 排定的那一次'
    return Alert(rule, kept, f'{job.namespace}/{job.cronjob}', reading)


def _cronjob(
    job: ScheduledJob,
    until: dt.timedelta,
    interval: dt.timedelta,
    *,
    created: dt.timedelta = dt.timedelta(0),
    scheduled: Sequence[dt.timedelta] = (),
    succeeded: Sequence[dt.timedelta] = (),
    restarts: Sequence[dt.timedelta] = (),
    begins: dt.timedelta = dt.timedelta(0),
) -> list[Series]:
    """kube-state-metrics' series for the row's CronJob from `begins` to `until`, one value per `interval`.

    The CronJob's creation is published from the start, which it is at
    or ahead of, and each scheduled run and each success at the time it names.
    kube-state-metrics restarts at each of `restarts`, for `RESTART`: each
    series that has a sample by then gets a stale marker there, and the value
    it holds at the restart's end from that end on.
    """
    labels = {'namespace': job.namespace, 'cronjob': job.cronjob, **KSM}

    def times(at: Mapping[dt.timedelta, dt.timedelta]) -> dict[dt.timedelta, Point]:
        """`at` as points: each time it holds, from the time it is keyed by."""
        published: dict[dt.timedelta, Point] = {time: timestamp(named - begins) for time, named in at.items()}
        for start in restarts:
            end = start + RESTART
            assert not [time for time in at if start <= time < end], f'{job.cronjob}: a value inside a restart'
            if any(time < start for time in at):
                published[start] = STALE
                published[end] = timestamp(at[max(time for time in at if time <= end)] - begins)
        return _begun(published, begins)

    out = [series('kube_cronjob_created', labels, times({dt.timedelta(0): created}), until - begins, interval)]
    for metric, at in (
        ('kube_cronjob_status_last_schedule_time', scheduled),
        ('kube_cronjob_status_last_successful_time', succeeded),
    ):
        if at:
            out.append(series(metric, labels, times({time: time for time in at}), until - begins, interval))
    return out


def _healthy(
    job: ScheduledJob,
    until: dt.timedelta,
    clock: dt.timedelta,
    *,
    first: dt.timedelta,
    run: dt.timedelta,
    created: dt.timedelta = dt.timedelta(0),
    begins: dt.timedelta = dt.timedelta(0),
) -> list[Series]:
    """The row's CronJob, its runs scheduled from `first` on, a period apart, and each succeeding `run` after it."""
    runs = [first + job.period * k for k in range((until - first) // job.period + 1)]
    return _cronjob(
        job, until, clock, created=created, scheduled=runs, succeeded=[at + run for at in runs], begins=begins
    )


def scheduled_jobs(group: Group) -> Iterator[Case]:
    """Every scenario of a CronJob on one row, and on each other row the one that reads what the row gives the rules.

    A row gives the family's templates, `stale` and `failed`, its CronJob, its
    period and its deadline. Beside those only its alerts' name and their
    playbook tell its rules from another row's.

    - **Every row** fails its first run beside every other row's CronJob
      running healthily (`_beside_the_others`), read to either side of its
      deadline and of its `max_age`. That is the case a row's selector can
      fail, and it fires both of the row's rules at the row's own times.
    - **`RESTARTED_ROW` alone** has the scenarios that read the templates'
      logic (`_scenarios`) -- healthy, never scheduled, failing its first
      run, succeeding late, and failing after a success -- and
      kube-state-metrics' restarts (`_restarted`). On another row each would
      prove the same logic again at other numbers.
    """

    def rules(job: ScheduledJob) -> tuple[Rule, Rule]:
        selected = {'namespace': job.namespace, 'cronjob': job.cronjob}
        return group.rule(f'{job.alert}Stale', **selected), group.rule(f'{job.alert}Failed', **selected)

    for job in SCHEDULED_ROWS:
        yield from _beside_the_others(job, *rules(job))
    yield from _scenarios(RESTARTED_ROW, *rules(RESTARTED_ROW))
    yield from _restarted(RESTARTED_ROW, *rules(RESTARTED_ROW))


def _beside_the_others(job: ScheduledJob, stale: Rule, failed: Rule) -> Iterator[Case]:
    """The row's first run fails and no other follows, while every other row's CronJob runs healthily: around the run's deadline, and around the row's `max_age`.

    Each check reads every row's alerts of its kind, so that a rule reading
    another row's CronJob is seen, also where the two rows share an alert's
    name. An alert is a function of the times its CronJob's series name, and
    of how long it has held for the failed one, so the first case begins just
    ahead of the failed run and the second just ahead of the `max_age`, and
    neither runs through the row's period.

    Every other row's CronJob was created twice its `max_age` ahead of the
    row's, and its first run is scheduled a step after that. So at every check
    its success alone keeps its alerts silent, and each of its rules is
    held to read it, however long its period is. Each of its runs succeeds a
    step after it is scheduled, the soonest its series spell, so that no
    evaluation finds one late.
    """
    clock = ROW_CLOCK
    margin = clock * MARGIN_STEPS
    due, old = job.period + job.deadline, conventions.max_age(job.period)

    def case(kind: str, begins: dt.timedelta, edge: dt.timedelta, rule: Rule, since: dt.timedelta) -> Case:
        """The names of `rule`'s kind, `margin` to either side of the time `edge` it fires at."""
        names = sorted({f'{row.alert}{rule["alert"].removeprefix(job.alert)}' for row in SCHEDULED_ROWS})
        after = edge + margin
        return Case(
            f'{job.namespace}/{job.cronjob}: the first run fails, every other CronJob healthy, {kind}',
            [
                *_cronjob(job, after, clock, scheduled=[job.period], begins=begins),
                *(
                    one
                    for row in SCHEDULED_ROWS
                    if row != job
                    for one in _healthy(
                        row,
                        after,
                        clock,
                        first=clock,
                        run=clock,
                        created=conventions.max_age(row.period) * -2,
                        begins=begins,
                    )
                ),
            ],
            [
                *(Check(edge - margin - begins, name) for name in names),
                *(
                    Check(
                        after - begins,
                        name,
                        [_job_alert(rule, job, after, since, begins)] if name == rule['alert'] else [],
                    )
                    for name in names
                ),
            ],
            clock,
            evaluation=clock,
        )

    yield case('at its deadline', job.period - margin, due, failed, job.period)
    yield case('at its max_age', old - 2 * margin, old, stale, dt.timedelta(0))


def _scenario(
    job: ScheduledJob,
    kind: str,
    inputs: Sequence[Series],
    checks: Sequence[Check],
    begins: dt.timedelta = dt.timedelta(0),
) -> Case:
    """A case from `begins` on, whose checks are timed from the CronJob's creation as its series' times are."""
    timed = [replace(check, at=check.at - begins) for check in checks]
    return Case(f'{job.namespace}/{job.cronjob}: {kind}', inputs, timed, EVALUATION_INTERVAL)


def _scenarios(job: ScheduledJob, stale: Rule, failed: Rule) -> Iterator[Case]:
    """The row's CronJob healthy, never scheduled, failing its first run, succeeding late, and failing after success.

    A case whose first check is about one run begins just ahead of that run.
    """

    def fire(rule: Rule, at: dt.timedelta, since: dt.timedelta) -> list[Alert]:
        return [_job_alert(rule, job, at, since, begins)]

    def quiet(*at: dt.timedelta) -> list[Check]:
        return [Check(time, rule['alert']) for time in at for rule in (stale, failed)]

    period, deadline, age = job.period, job.deadline, conventions.max_age(job.period)
    clock = EVALUATION_INTERVAL
    margin, run = clock * MARGIN_STEPS, clock * RUN_STEPS
    begins = dt.timedelta(0)
    until = period * 5
    yield _scenario(
        job,
        'every run succeeds',
        _healthy(job, until, clock, first=period, run=run),
        quiet(period / 2, period + deadline + margin, age + margin, period * 2 + deadline + margin),
    )
    # Long enough ahead of the `max_age` that a failed alert would have waited out its deadline.
    begins = age - deadline - 2 * margin
    yield _scenario(
        job,
        'never scheduled',
        _cronjob(job, until, clock, begins=begins),
        [
            *quiet(age - margin),
            Check(age + margin, stale['alert'], fire(stale, age + margin, dt.timedelta(0))),
            Check(age + margin, failed['alert']),
        ],
        begins,
    )
    begins = period - margin
    yield _scenario(
        job,
        'the first run fails',
        _cronjob(job, until, clock, scheduled=[period], begins=begins),
        [
            *quiet(period + deadline - margin),
            Check(period + deadline + margin, failed['alert'], fire(failed, period + deadline + margin, period)),
            Check(age + margin, stale['alert'], fire(stale, age + margin, dt.timedelta(0))),
            Check(age + margin, failed['alert'], fire(failed, age + margin, period)),
        ],
        begins,
    )
    yield _scenario(
        job,
        'the first run succeeds just inside its deadline',
        _cronjob(job, until, clock, scheduled=[period], succeeded=[period + deadline - margin], begins=begins),
        quiet(period + deadline - 2 * margin, period + deadline + margin, age + margin),
        begins,
    )
    begins = period * 2 - margin
    recovery = period * 3 + run
    yield _scenario(
        job,
        'a run fails after one succeeds, and the next succeeds',
        _cronjob(
            job,
            until,
            clock,
            scheduled=[period, period * 2, period * 3],
            succeeded=[period + run, recovery],
            begins=begins,
        ),
        [
            *quiet(period * 2 + deadline - margin),
            Check(
                period * 2 + deadline + margin,
                failed['alert'],
                fire(failed, period * 2 + deadline + margin, period * 2),
            ),
            Check(period + run + age - margin, stale['alert']),
            Check(
                period + run + age + margin,
                stale['alert'],
                fire(stale, period + run + age + margin, period + run),
            ),
            Check(recovery - margin, failed['alert'], fire(failed, recovery - margin, period * 3)),
            *quiet(recovery + margin),
        ],
        begins,
    )


def _restarted(job: ScheduledJob, stale: Rule, failed: Rule) -> Iterator[Case]:
    """kube-state-metrics restarting while the row's verdicts stand: inside a failed run's deadline, and after.

    A restart inside the deadline leaves the failed alert firing at the
    deadline, and one while both alerts fire leaves both firing through it. A
    run that succeeds as kube-state-metrics comes back from a restart clears
    the failed alert at once, which the last value before the restart does
    not hold back.
    """
    period, deadline, age = job.period, job.deadline, conventions.max_age(job.period)
    clock = EVALUATION_INTERVAL
    margin = clock * MARGIN_STEPS
    begins = period - margin
    inside = period + clock * (deadline / 2 // clock)
    after = age + margin * 2
    during = after + RESTART / 2
    until = after + RESTART + margin
    yield _scenario(
        job,
        'kube-state-metrics restarts while the first run fails',
        _cronjob(job, until, clock, scheduled=[period], restarts=[inside, after], begins=begins),
        [
            Check(period + deadline - margin, failed['alert']),
            Check(
                period + deadline + margin,
                failed['alert'],
                [_job_alert(failed, job, period + deadline + margin, period, begins)],
            ),
            Check(during, stale['alert'], [_job_alert(stale, job, during, dt.timedelta(0), begins)]),
            Check(during, failed['alert'], [_job_alert(failed, job, during, period, begins)]),
        ],
        begins,
    )
    back = period * 2 + clock * (deadline / 2 // clock)
    # Long enough ahead of the restart that the alert has waited out its deadline.
    begins = back - RESTART - deadline - margin * 2
    until = back + margin * 2
    yield _scenario(
        job,
        'a run fails, and the next succeeds as kube-state-metrics comes back from a restart',
        _cronjob(
            job,
            until,
            clock,
            scheduled=[period, period * 2],
            succeeded=[back],
            restarts=[back - RESTART],
            begins=begins,
        ),
        [
            Check(
                back - RESTART - margin,
                failed['alert'],
                [_job_alert(failed, job, back - RESTART - margin, period * 2, begins)],
            ),
            Check(
                back - RESTART / 2, failed['alert'], [_job_alert(failed, job, back - RESTART / 2, period * 2, begins)]
            ),
            Check(back + margin, failed['alert']),
        ],
        begins,
    )


# -- scrape-targets -----------------------------------------------------------------

#: How often the family's cases are evaluated: a target that fails and one that
#: answers change nothing between two whole minutes, and the pendings are
#: minutes long. The family is the widest there is, a rule for each job.
TARGETS_CLOCK = _minutes(1)


def scrape_targets(group: Group) -> Iterator[Case]:
    """Each watched job's scrape failing, leaving discovery and never reporting; vmagent stopping; restarts; and the cloud nodes cut off.

    The jobs are the ones the declared family watches, read off its rules, and
    each has a target of its own, on a cloud node for each of `CLOUD_JOBS`.
    `ScraperDown` and the per-job alerts are timed by `TARGET_DOWN_PENDING`,
    which each is declared to wait out. A job is one alert carrying the job
    alone, however many of its targets fail and whichever way.

    The per-job alerts are one template over the job's name. So every job's
    is held to read its own job, and no other's, in the cases where the jobs
    fail in turn; and a case about what the template does with a job's
    samples takes one job alone (`_one_target_down`).
    """
    scraper, cut_off = group.rule(SCRAPER_DOWN.alert), group.rule(CLOUD_NODES_UNREACHABLE.alert)
    watched = {rule['labels'][JOB_LABEL]: rule for rule in group.rules if rule['alert'] == TARGET_DOWN}
    # Every cloud job but the last at one end, and the last at the other: with
    # all of them down at once, the cloud nodes are out of reach.
    jobs = [*CLOUD_JOBS[:-1], *sorted(set(watched) - set(CLOUD_JOBS)), CLOUD_JOBS[-1]]
    instances = {job: f'10.0.0.{index}:8080' for index, job in enumerate(jobs, start=1)}
    pending = TARGET_DOWN_PENDING
    start = dt.timedelta(0)

    def up(job: str, points: Mapping[dt.timedelta, Point], until: dt.timedelta, instance: str | None = None) -> Series:
        node = {'node': conventions.CLOUD_NODES[0]} if job in CLOUD_JOBS else {}
        return series('up', {JOB_LABEL: job, 'instance': instance or instances[job], **node}, points, until)

    def down(*names: str) -> list[Alert]:
        return [Alert(watched[job], {JOB_LABEL: job}, job) for job in names]

    # Each job is away long enough that its alert is read twice, and the jobs
    # go two margins apart, so each check has the alert of the job before last
    # ended, of the last two firing, and of the next not yet.
    apart = 2 * MARGIN
    gone = {job: _minutes(5) + apart * index for index, job in enumerate(jobs)}
    back = {job: at + pending + 2 * apart for job, at in gone.items()}
    read = [at + pending + MARGIN for at in gone.values()]
    until = read[-1] + 2 * apart
    ways: Mapping[str, Point] = {"each target's scrape fails": 0, 'each target leaves service discovery': STALE}
    for way, sample in ways.items():
        yield Case(
            f'{way}, one after another, and reports again',
            [up(job, {start: 1, gone[job]: sample, back[job]: 1}, until) for job in jobs],
            [
                Check(gone[jobs[0]] + pending - MARGIN, TARGET_DOWN),
                *(
                    Check(at, TARGET_DOWN, down(*(job for job in jobs if gone[job] + pending < at < back[job])))
                    for at in (*read, until)
                ),
                *(Check(at, rule['alert']) for at in (*read, until) for rule in (scraper, cut_off)),
            ],
            evaluation=TARGETS_CLOCK,
        )

    until = _minutes(40)
    stops = _minutes(10)
    # The home on the internet until every scrape stops.
    written = series(ISSUE_WRITES, ISSUE_WRITES_LABELS, {**_writes([stops / 2, stops - MARGIN]), stops: None}, until)
    in_reach = Check(until - MARGIN, CLOUD_NODES_UNREACHABLE.alert)
    # A series that ends with no marker is read until its last sample is a
    # query step old, five minutes at vmalert's default (`TARGET_DOWN_PENDING`).
    step = _minutes(5)
    yield Case(
        "vmagent stops: every target's series ends with no marker, within one scrape of one another",
        [
            *(
                up(job, {start: 1, stops + SCRAPE_INTERVAL * (index % 2): None}, until)
                for index, job in enumerate(jobs)
            ),
            written,
        ],
        [
            *(Check(stops + _minutes(m), TARGET_DOWN) for m in (4, 5, 6, 7, 10, 15, 20)),
            Check(stops + step + pending - 2 * MARGIN, scraper['alert']),
            Check(stops + step + pending + 2 * MARGIN, scraper['alert'], [Alert(scraper)]),
            Check(until - MARGIN, scraper['alert'], [Alert(scraper)]),
            in_reach,
        ],
        evaluation=TARGETS_CLOCK,
    )
    yield Case(
        'every target leaves service discovery at once',
        [*(up(job, {start: 1, stops: STALE}, until) for job in jobs), written],
        [
            *(Check(stops + _minutes(m), TARGET_DOWN) for m in (1, 4, 6, 10)),
            Check(stops + pending - MARGIN, scraper['alert']),
            Check(stops + pending + MARGIN, scraper['alert'], [Alert(scraper)]),
            in_reach,
        ],
        evaluation=TARGETS_CLOCK,
    )

    yield from _one_target_down(jobs[-2], watched, up)
    yield from _cloud_nodes_cut_off(group, jobs)


def _one_target_down(
    job: str,
    watched: Mapping[str, Rule],
    up: Callable[..., Series],
) -> Iterator[Case]:
    """What the per-job alert's template does with one job's samples, beside a cloud node's target that reports."""
    pending, start, stops = TARGET_DOWN_PENDING, dt.timedelta(0), _minutes(5)
    until = stops + pending + _minutes(10)
    fails: Mapping[dt.timedelta, Point] = {start: 1, stops: 0}
    leaves: Mapping[dt.timedelta, Point] = {start: 1, stops: STALE}
    fires = [Alert(watched[job], {JOB_LABEL: job}, job)]

    def case(name: str, targets: Sequence[Mapping[dt.timedelta, Point]], checks: Sequence[Check]) -> Case:
        return Case(
            f'{job}: {name}',
            [
                up(CLOUD_JOBS[0], {start: 1}, until),
                *(up(job, points, until, f'10.0.1.{index}:8080') for index, points in enumerate(targets)),
            ],
            checks,
            among=[watched[job]],
            evaluation=TARGETS_CLOCK,
        )

    def fires_from(begins: dt.timedelta, margin: dt.timedelta = MARGIN) -> list[Check]:
        return [Check(begins + pending - MARGIN, TARGET_DOWN), Check(begins + pending + margin, TARGET_DOWN, fires)]

    yield case('no target ever reports', [], fires_from(start))
    # Read as the case above reads the vmagent that stops.
    yield case(
        "the target's series ends with no marker",
        [{start: 1, stops: None}],
        [Check(stops + pending, TARGET_DOWN), *fires_from(stops + _minutes(5), 2 * MARGIN)],
    )
    yield case("two targets' scrapes fail", [fails, fails], fires_from(stops))
    yield case("one target's scrape fails and another leaves service discovery", [fails, leaves], fires_from(stops))
    restarted = pending - 2 * MARGIN
    yield case(
        'the target restarts, the new one reporting inside the pending after the old one leaves',
        [leaves, {stops + restarted: 1}],
        [
            Check(at, TARGET_DOWN)
            for at in (stops + MARGIN, stops + restarted - MARGIN, stops + pending + MARGIN, until - MARGIN)
        ],
    )
    yield case(
        "the target's scrape fails for less than the pending",
        [{**fails, stops + pending - MARGIN: 1}],
        [Check(stops + _minutes(m), TARGET_DOWN) for m in (2, 4, 5, 6, 10)],
    )


def _cloud_nodes_cut_off(group: Group, jobs: Sequence[str]) -> Iterator[Case]:
    """Every cloud node out of vmagent's reach, with the home on the internet and without it, one of them alone, and all for less than the alert waits.

    Every job has a target on each cloud node and one at home, which
    answers throughout, so a job's own alert is due in each case but for what
    holds it back, the same in every job's: the cases read it of a cloud job
    and of another, and the one in which nothing holds it back, of every
    watched job. The home is on the internet while the issue receiver writes,
    and its writes lie as far apart as they come: the check-in's repeat, the
    group interval after it, and a minute for a second attempt.
    """
    cut_off = group.rule(CLOUD_NODES_UNREACHABLE.alert)
    alert = cut_off['alert']
    pending = _pending(cut_off)
    two = (jobs[0], jobs[-2])
    per_job = {job: group.rule(TARGET_DOWN, **{JOB_LABEL: job}) for job in jobs}
    among = [cut_off, *(per_job[job] for job in two)]
    start = dt.timedelta(0)
    cut = _minutes(14)
    until = cut + _minutes(80)
    apart = ISSUE_LEG_REPEAT + HEARTBEAT_GROUP_INTERVAL + _minutes(1)

    def targets(cloud: Mapping[str, Mapping[dt.timedelta, Point]], names: Sequence[str] = two) -> list[Series]:
        nodes = {**{node: {start: 1} for node in conventions.ALL_NODES}, **cloud}
        return [
            series('up', {JOB_LABEL: job, 'instance': f'{node}:{job}', 'node': node}, points, until)
            for node, points in nodes.items()
            for job in names
        ]

    def every(points: Mapping[dt.timedelta, Point]) -> list[Series]:
        return targets(dict.fromkeys(conventions.CLOUD_NODES, points))

    def online(*spells: tuple[dt.timedelta, dt.timedelta], ends: Mapping[dt.timedelta, Point] | None = None) -> Series:
        """The receiver's count, with a write at the start of each spell and every `apart` after it, to the spell's end.

        `ends` is where the series itself ends, if it does.
        """
        at = [begins + apart * n for begins, last in spells for n in range((last - begins) // apart + 1)]
        points: dict[dt.timedelta, Point] = {**_writes([time + SCRAPE_INTERVAL for time in at]), **(ends or {})}
        return series(ISSUE_WRITES, ISSUE_WRITES_LABELS, points, until)

    def minutes(begins: dt.timedelta, ends: dt.timedelta) -> list[dt.timedelta]:
        return [begins + _minutes(m) for m in range((ends - begins) // _minutes(1) + 1)]

    def held_back(begins: dt.timedelta) -> list[Check]:
        return [Check(time, TARGET_DOWN) for time in minutes(begins, until)]

    def silent(begins: dt.timedelta, ends: dt.timedelta) -> list[Check]:
        return [Check(time, alert) for time in minutes(begins, ends)]

    def firing(begins: dt.timedelta, ends: dt.timedelta) -> list[Check]:
        return [Check(time, alert, [Alert(cut_off)]) for time in minutes(begins, ends)]

    always = online((start, until))
    back = cut + _minutes(40)
    yield Case(
        'every cloud node is cut off, and back',
        [*every({start: 1, cut: 0, back: 1}), always],
        [
            *held_back(cut),
            *silent(cut, cut + pending - MARGIN),
            *firing(cut + pending + MARGIN, back - MARGIN),
            Check(back + MARGIN, alert),
        ],
        among=among,
        evaluation=TARGETS_CLOCK,
    )
    unlisted = cut + pending + _minutes(5)
    yield Case(
        'every cloud node is cut off, and vmagent, restarted, finds no target but the homelab host',
        [
            *targets(
                {
                    **{node: {start: 1, cut: 0, unlisted: STALE} for node in conventions.CLOUD_NODES},
                    conventions.HOMELAB_NODE: {start: 1, unlisted: STALE},
                }
            ),
            series('up', {JOB_LABEL: homelab_host.JOB, 'instance': 'the-host:9100'}, {start: 1}, until),
            online((start, unlisted), ends={unlisted: STALE}),
        ],
        [
            *held_back(cut),
            Check(cut + pending - MARGIN, alert),
            *firing(cut + pending + MARGIN, unlisted - MARGIN),
            *silent(unlisted + HOME_ONLINE_WINDOW + 2 * MARGIN, until),
        ],
        among=among,
        evaluation=TARGETS_CLOCK,
    )
    yield Case(
        'one cloud node is cut off',
        [*targets({conventions.CLOUD_NODES[0]: {start: 1, cut: 0}}, jobs), always],
        [
            Check(cut + pending + MARGIN, alert),
            Check(
                cut + TARGET_DOWN_PENDING + MARGIN,
                TARGET_DOWN,
                [Alert(per_job[job], {JOB_LABEL: job}, job) for job in jobs],
            ),
        ],
        evaluation=TARGETS_CLOCK,
    )
    short = cut + TARGET_DOWN_PENDING + MARGIN
    yield Case(
        'every cloud node is cut off for less than the alert waits',
        [*every({start: 1, cut: 0, short: 1}), always],
        [*held_back(cut), *silent(cut, cut + pending + MARGIN)],
        among=among,
        evaluation=TARGETS_CLOCK,
    )
    returns = cut + _minutes(40)
    yield Case(
        'the whole home is offline from the moment of a write on, and KubeSpan is back some minutes after the internet',
        [*every({start: 1, cut: 0, returns + _minutes(6): 1}), online((start, cut), (returns, until))],
        [*held_back(cut), *silent(cut, until)],
        among=among,
        evaluation=TARGETS_CLOCK,
    )
    yield Case(
        'the whole home is offline, and the cloud nodes stay cut off once it has the internet again',
        [*every({start: 1, cut: 0}), online((start, cut), (returns, until))],
        [
            *held_back(cut),
            *silent(cut, returns + pending - MARGIN),
            *firing(returns + pending + 2 * MARGIN, until - MARGIN),
        ],
        among=among,
        evaluation=TARGETS_CLOCK,
    )
    stops, resumes = cut + _minutes(21), cut + _minutes(45)
    yield Case(
        'every cloud node is cut off, and GitHub answers no write for a while',
        [*every({start: 1, cut: 0}), online((start, stops), (resumes, until))],
        [
            *held_back(cut),
            *firing(cut + pending + MARGIN, stops + HOME_ONLINE_WINDOW - MARGIN),
            *silent(stops + HOME_ONLINE_WINDOW + 2 * MARGIN, resumes + pending - MARGIN),
            *firing(resumes + pending + 2 * MARGIN, until - MARGIN),
        ],
        among=among,
        evaluation=TARGETS_CLOCK,
    )


# -- kubeconfig-copy ----------------------------------------------------------------


def kubeconfig_copy(group: Group) -> Iterator[Case]:
    """The copy's certificate before the margin ahead of its expiry, and from it on.

    The time the alert fires from is the copy's `NotAfter` less the margin,
    read off the copy the program was declared with rather than off the
    expression. The rule reads no series, so no case writes one.
    """
    rule = group.rule(KUBECONFIG_COPY)
    fires = COPY_NOT_AFTER - conventions.KUBECONFIG_ALERT_MARGIN - dt.datetime.fromtimestamp(T0, dt.UTC)
    yield Case(
        'the copy is short of the margin ahead of its expiry',
        [],
        [Check(dt.timedelta(0), rule['alert']), Check(fires - MARGIN, rule['alert'])],
    )
    yield Case(
        'the copy is inside the margin ahead of its expiry',
        [],
        [
            Check(fires + MARGIN, rule['alert'], [Alert(rule)]),
            Check(fires + _minutes(20), rule['alert'], [Alert(rule)]),
        ],
    )


# -- The readings ------------------------------------------------------------------

#: The labels the legacy cluster's series carry in the history beside their own.
LEGACY = {readings.CLUSTER_LABEL: 'legacy'}

#: How many operations an etcd member observes a step in these cases: two a second.
OPERATIONS = 60.0

#: The bucket edges the cases' histograms are written with, `+Inf` last. etcd's
#: apply edge nearest under a second and its WAL fsync edge nearest a second are
#: among them (`readings.APPLY_SECOND`, `readings.WAL_FSYNC_SECOND`).
EDGES = (
    '0.008',
    '0.016',
    '0.032',
    '0.064',
    '0.128',
    '0.256',
    readings.APPLY_SECOND,
    readings.WAL_FSYNC_SECOND,
    '+Inf',
)


#: A mebibyte, the unit the sizes of the cases of etcd's database are written in.
MIB = 2**20


def _legacy(inputs: Sequence[Series]) -> list[Series]:
    """The same series, as the history holds the legacy cluster's."""
    return [Series(one.metric, {**one.labels, **LEGACY}, one.values) for one in inputs]


def _empty(group: Group, at: dt.timedelta) -> list[Sample]:
    """Every record of the group, reading nothing at `at`."""
    return [Sample(at, record) for record in sorted(group.records)]


def _quiet(group: Group, *at: dt.timedelta) -> list[Check]:
    """No alert of the group firing at any of `at`."""
    return [Check(time, alert) for time in at for alert in sorted(group.alerts)]


def _p99(lower: float, upper: float) -> float:
    """The 99th percentile of observations that all fall in one bucket, as `histogram_quantile` places it."""
    return lower + (upper - lower) * 0.99


def _bucketed(edge: str) -> dict[str, float]:
    """Each bucket's share of a step's observations where every observation falls in the bucket ending at `edge`."""
    reached = False
    shares: dict[str, float] = {}
    for one in EDGES:
        reached = reached or one == edge
        shares[one] = OPERATIONS if reached else 0.0
    return shares


def _histogram(
    metric: str, labels: Labels, phases: Mapping[dt.timedelta, Mapping[str, float]], until: dt.timedelta
) -> list[Series]:
    """A histogram's buckets and count, each phase giving each bucket's growth a step from its time on."""
    out = [
        counter(f'{metric}_bucket', {**labels, 'le': edge}, {at: phase[edge] for at, phase in phases.items()}, until)
        for edge in EDGES
    ]
    out.append(counter(f'{metric}_count', labels, {at: phase['+Inf'] for at, phase in phases.items()}, until))
    return out


def _database(
    node: str,
    index: int,
    sizes: Mapping[dt.timedelta, Point],
    quota: Mapping[dt.timedelta, Point],
    until: dt.timedelta,
) -> list[Series]:
    """An etcd member's database file and its quota, at each of `sizes` and `quota` from its time on, 10 MiB of the file in use."""
    labels = {JOB_LABEL: ETCD_JOB, 'node': node, 'instance': f'10.0.1.{index}:2381'}
    start = dt.timedelta(0)
    return [
        series('etcd_mvcc_db_total_size_in_bytes', labels, sizes, until),
        series('etcd_mvcc_db_total_size_in_use_in_bytes', labels, {start: 10 * MIB}, until),
        series('etcd_server_quota_backend_bytes', labels, quota, until),
    ]


def _member(node: str, index: int, slow: dt.timedelta | None, until: dt.timedelta) -> list[Series]:
    """An etcd member, healthy, and from `slow` on, where given, slow and without a leader.

    Healthy, every fsync, commit and peer round trip takes under 8 ms, and
    every apply between 32 and 64 ms, 50 ms on average. Slow, every fsync
    takes over 8 ms, half over 16 ms and one in sixty over
    `readings.WAL_FSYNC_SECOND`, every
    commit 32 to 64 ms, every apply 128 to 256 ms, 200 ms on average, every
    round trip 64 to 128 ms; one heartbeat and one proposal fail a step, the
    leader changes once at `slow`, and the member has no leader from then on.
    Its database file stands at 30 MiB throughout.
    """
    labels = {JOB_LABEL: ETCD_JOB, 'node': node, 'instance': f'10.0.1.{index}:2381'}
    start = dt.timedelta(0)

    def turns[T](healthy: T, degraded: T) -> dict[dt.timedelta, T]:
        changes = {start: healthy}
        if slow is not None:
            changes[slow] = degraded
        return changes

    def phases(healthy: Mapping[str, float], degraded: Mapping[str, float]) -> dict[dt.timedelta, Mapping[str, float]]:
        return turns(healthy, degraded)

    def slopes(healthy: float, degraded: float) -> dict[dt.timedelta, float]:
        return turns(healthy, degraded)

    # Every fsync over 8 ms, half of them over 16 ms, and one a step past the
    # edge nearest a second.
    stalled = dict.fromkeys(EDGES, OPERATIONS - 1) | {'0.008': 0.0, '0.016': OPERATIONS / 2, '+Inf': OPERATIONS}
    leader = {start: 0.0} if slow is None else {start: 0.0, slow: 1.0, slow + SCRAPE_INTERVAL: 0.0}
    has_leader: dict[dt.timedelta, Point] = dict(turns(1, 0))
    return [
        *_histogram('etcd_disk_wal_fsync_duration_seconds', labels, phases(_bucketed('0.008'), stalled), until),
        *_histogram(
            'etcd_disk_backend_commit_duration_seconds', labels, phases(_bucketed('0.008'), _bucketed('0.064')), until
        ),
        *_histogram(
            'etcd_server_apply_duration_seconds', labels, phases(_bucketed('0.064'), _bucketed('0.256')), until
        ),
        counter('etcd_server_apply_duration_seconds_sum', labels, slopes(3, 12), until),
        *_histogram(
            'etcd_network_peer_round_trip_time_seconds',
            {**labels, 'To': 'peer'},
            phases(_bucketed('0.008'), _bucketed('0.128')),
            until,
        ),
        counter('etcd_server_leader_changes_seen_total', labels, leader, until),
        counter('etcd_server_heartbeat_send_failures_total', labels, slopes(0, 1), until),
        counter('etcd_server_proposals_failed_total', labels, slopes(0, 1), until),
        series('etcd_server_has_leader', labels, has_leader, until),
        *_database(node, index, {start: 30 * MIB}, {start: 2048 * MIB}, until),
    ]


def etcd(group: Group) -> Iterator[Case]:
    """Every member healthy; one turning slow beside healthy peers; members no longer read; the legacy cluster's series alone; a database that fills; and writes that stop.

    A member's stall over a second raises `EtcdDiskStall` on it; one member
    without a leader raises the routine `EtcdNoLeader` on it, and the quorum
    reads 1 while its peers have one.
    """
    until = _minutes(40)
    at = _minutes(20)
    healthy = {
        'etcd_wal_fsync_p99': _p99(0, 0.008),
        'etcd_wal_fsyncs_over_1s': 0,
        'etcd_backend_commit_p99': _p99(0, 0.008),
        'etcd_apply_mean': 0.05,
        'etcd_apply_p99': _p99(0.032, 0.064),
        'etcd_applies_over_1s': 0,
        'etcd_leader_changes': 0,
        'etcd_heartbeat_send_failures': 0,
        'etcd_proposals_failed': 0,
        'etcd_store_file': 30 * MIB,
        'etcd_store_in_use': 10 * MIB,
    }
    nodes = conventions.CLOUD_NODES

    def node(name: str) -> dict[str, str]:
        return {'node': name}

    def members(*slow: str, at_minute: dt.timedelta | None = None) -> list[Series]:
        return [
            series
            for index, name in enumerate(nodes)
            for series in _member(name, 11 + index, at_minute if name in slow else None, until)
        ]

    yield Case(
        'every member healthy',
        members(),
        _quiet(group, at),
        samples=[
            *(Sample(at, group.record(name), [(node(one), value) for one in nodes]) for name, value in healthy.items()),
            Sample(
                at,
                group.record('etcd_peer_round_trip_p99'),
                [({'node': one, 'To': 'peer'}, _p99(0, 0.008)) for one in nodes],
            ),
            Sample(at, group.record('etcd_quorum'), [({}, 1)]),
        ],
    )
    slow = _minutes(10)
    late = slow + _minutes(10)
    stall = group.rule('EtcdDiskStall')
    alone = group.rule('EtcdNoLeader', tier=Tier.ROUTINE.value)
    fired = slow + _minutes(5) + 2 * MARGIN
    first = nodes[0]
    inputs = members(first, at_minute=slow)
    yield Case(
        'one member turns slow',
        inputs,
        [
            *_quiet(group, slow - MARGIN),
            Check(fired, stall['alert'], [Alert(stall, node(first), first, count=10)]),
            Check(fired, alone['alert'], [Alert(alone, node(first), first)]),
        ],
        samples=[
            Sample(
                late,
                group.record('etcd_wal_fsyncs_over_1s'),
                [(node(first), 10), *((node(one), 0) for one in nodes[1:])],
            ),
            Sample(
                late,
                group.record('etcd_backend_commit_p99'),
                [(node(first), _p99(0.032, 0.064)), *((node(one), _p99(0, 0.008)) for one in nodes[1:])],
            ),
            Sample(
                late, group.record('etcd_apply_mean'), [(node(first), 0.2), *((node(one), 0.05) for one in nodes[1:])]
            ),
            Sample(
                late, group.record('etcd_leader_changes'), [(node(first), 1), *((node(one), 0) for one in nodes[1:])]
            ),
            Sample(
                late,
                group.record('etcd_heartbeat_send_failures'),
                [(node(first), 10), *((node(one), 0) for one in nodes[1:])],
            ),
            Sample(late, group.record('etcd_quorum'), [({}, 1)]),
        ],
    )
    yield Case(
        "the legacy cluster's members alone",
        _legacy(inputs),
        _quiet(group, late),
        samples=_empty(group, late),
    )
    yield from _etcd_unread(group)
    yield from _etcd_gap(group)
    yield from _etcd_store(group)
    yield from _etcd_writes(group)


def _etcd_unread(group: Group) -> Iterator[Case]:
    """Every member but one no longer read, the last keeping its leader, and losing it; and one that loses it beside one whose gauge stays at 1.

    A member reads alike whether it is down or only out of vmagent's sight, so
    the members that are read decide. Where each has a leader, nothing is
    raised. One without a leader has lost the quorum with those not read,
    which raises the urgent `EtcdNoLeader` alone, and a peer that still reads
    1, as one whose disk hangs does, does not outvote it.
    """
    until, gone = _minutes(40), _minutes(10)
    late = gone + _minutes(10)
    lost = group.rule('EtcdNoLeader', tier=Tier.URGENT.value)
    nodes = conventions.CLOUD_NODES

    def has_leader(node: str, then: Point) -> Series:
        labels = {JOB_LABEL: ETCD_JOB, 'node': node}
        after = {gone + SCRAPE_INTERVAL: None} if then == STALE else {}
        return series('etcd_server_has_leader', labels, {dt.timedelta(0): 1, gone: then, **after}, until)

    def left(*read: Point) -> list[Series]:
        """Every member, the last ones read as `read` from `gone` on, and the others not at all."""
        unread: list[Point] = [STALE] * (len(nodes) - len(read))
        states: list[Point] = [*unread, *read]
        return [has_leader(node, then) for node, then in zip(nodes, states, strict=True)]

    yield Case(
        'one member read, which has a leader',
        left(1),
        _quiet(group, late),
        samples=[Sample(late, group.record('etcd_quorum'), [({}, 1)])],
    )
    for name, read, counts in (
        ('one member read, which loses its leader', (0,), '读到 1 个，0 个有领导者'),
        (
            "two members read, one losing its leader and the other's gauge staying at 1",
            (1, 0),
            '读到 2 个，1 个有领导者',
        ),
    ):
        yield Case(
            name,
            left(*read),
            [
                Check(gone + _pending(lost) - MARGIN, lost['alert']),
                Check(late, lost['alert'], [Alert(lost, reading=f'{len(nodes)} 个成员中{counts}')]),
            ],
            samples=[Sample(late, group.record('etcd_quorum'), [({}, 0)])],
        )


def _etcd_store(group: Group) -> Iterator[Case]:
    """One member's file grown past half of what the hourly snapshot has room for; and one past half of the quota it reports.

    The first raises the `routine` alert alone, by the file of the one member
    and not by what is in use in it. In the second every file is the same
    size, and one member's quota, half of the others', makes its file more
    than half of it, which raises the `urgent` alert beside the `routine` one,
    through two scrapes that read no quota.
    """
    start, grown, until = dt.timedelta(0), _minutes(10), _minutes(20)
    filling = 'EtcdStoreFilling'
    outgrowing = group.rule(filling, tier=Tier.ROUTINE.value)
    full = group.rule(filling, tier=Tier.URGENT.value)
    first, *others = conventions.CLOUD_NODES
    default: dict[dt.timedelta, Point] = {start: 2048 * MIB}
    # No sample at the check and the scrape before it.
    halved: dict[dt.timedelta, Point] = {
        start: 1024 * MIB,
        grown - SCRAPE_INTERVAL: STALE,
        grown + SCRAPE_INTERVAL: 1024 * MIB,
    }

    def member(
        index: int, name: str, sizes: Mapping[dt.timedelta, Point], quota: Mapping[dt.timedelta, Point]
    ) -> list[Series]:
        return _database(name, 11 + index, sizes, quota, until)

    yield Case(
        "one member's file grows past half of what the hourly snapshot has room for",
        [
            *member(0, first, {start: 100 * MIB, grown: 1000 * MIB}, default),
            *(one for index, name in enumerate(others, 1) for one in member(index, name, {start: 30 * MIB}, default)),
        ],
        [
            Check(grown - MARGIN, filling),
            Check(grown + 2 * MARGIN, filling, [Alert(outgrowing, reading='最大的文件 1000MiB')]),
        ],
    )
    yield Case(
        "a member's file is past half of its own quota",
        [
            *member(0, first, {start: 600 * MIB}, halved),
            *(one for index, name in enumerate(others, 1) for one in member(index, name, {start: 600 * MIB}, default)),
        ],
        [
            Check(
                grown,
                filling,
                [
                    Alert(outgrowing, reading='最大的文件 600MiB'),
                    Alert(full, reading='有个成员的文件占上限的 58.59%'),
                ],
            ),
        ],
    )


def _etcd_writes(group: Group) -> Iterator[Case]:
    """Every write refused under etcd's `CORRUPT` alarm; and a member that stands still beside peers that write, and a gap in every member's scrapes.

    The first is a record of three scratch members, a sample a scrape. The
    alarm comes under a minute before the count stops at 1385. The second
    member, healthy, restarts under it and counts from 0, and so does the
    third, the one at fault, once it is made again; writes pass from 14
    minutes on. In the second case nothing is raised: one member that applies
    puts is enough, and as the scrapes resume, the one sample read shows no
    increase until the next.
    """
    stopped = group.rule('EtcdNoWrites')
    nodes = conventions.CLOUD_NODES

    def puts(node: str, values: str) -> Series:
        return Series('etcd_mvcc_put_total', {JOB_LABEL: ETCD_JOB, 'node': node}, values)

    rising = '768 822 876 929 983 1037 1091 1145 1199 1252 1306 1360'
    last, passed = _minutes(6), _minutes(14)
    fired = last + _minutes(5)
    yield Case(
        'every write refused under an alarm, across a restart of two members',
        [
            puts(node, f'{rising} {then}')
            for node, then in zip(
                nodes,
                (
                    '1385+0x15 1424 1463 1503',
                    '1385 1385 1385 stale _ 0+0x10 39 78 118',
                    '1385 1385 1385 1385 stale _x10 0 39 78 118',
                ),
                strict=True,
            )
        ],
        [
            Check(fired - MARGIN, stopped['alert']),
            Check(fired + MARGIN, stopped['alert'], [Alert(stopped)]),
            Check(passed + MARGIN, stopped['alert']),
        ],
    )
    first, *others = nodes
    read, gap, after = 30, 20, 20
    resumed = SCRAPE_INTERVAL * (read + gap + 1)
    yield Case(
        "one member's count stands still beside peers that write, and every member's scrapes stop for ten minutes",
        [
            puts(first, f'500+0x{read} _x{gap} 500+0x{after}'),
            *(puts(node, f'1000+50x{read} _x{gap} 3500+50x{after}') for node in others),
        ],
        _quiet(group, _minutes(12), resumed, resumed + SCRAPE_INTERVAL, resumed + _minutes(8)),
    )


def _etcd_gap(group: Group) -> Iterator[Case]:
    """A member's slow counters, standing above 0, read again after a scrape gap longer than their windows.

    No counter moves, so no record rises above 0: a window that starts in the
    gap is not read at all until the counter has been read at its start again.
    """
    read, gap, after = 60, 40, 100
    resumed = SCRAPE_INTERVAL * (read + gap + 1)
    labels = {JOB_LABEL: ETCD_JOB, 'node': 'cp1', 'instance': '10.0.1.11:2381'}

    def standing(metric: str, value: int) -> Series:
        return Series(metric, labels, f'{value}+0x{read} _x{gap} {value}+0x{after - 1}')

    counters = {
        'etcd_leader_changes': standing('etcd_server_leader_changes_seen_total', 2),
        'etcd_heartbeat_send_failures': standing('etcd_server_heartbeat_send_failures_total', 5),
        'etcd_proposals_failed': standing('etcd_server_proposals_failed_total', 2),
    }
    yield Case(
        "a member's counters read again after a scrape gap",
        [*counters.values(), standing('etcd_server_has_leader', 1)],
        samples=[
            *(Sample(resumed + _minutes(3), group.record(name)) for name in counters),
            *(Sample(resumed + _minutes(20), group.record(name), [({'node': 'cp1'}, 0)]) for name in counters),
        ],
    )


def _exporter(node: str) -> dict[str, str]:
    """The labels the node exporter's series carry on `node`."""
    return {JOB_LABEL: NODE_EXPORTER_JOB, 'node': node, 'instance': f'{node}.internal:9100'}


#: The nodes of the node exporter's cases: a control plane, and the worker,
#: which no budget binds.
CONTROL = conventions.CLOUD_NODES[0]
WORKER = conventions.HOMELAB_NODE


def _cpu_inputs(until: dt.timedelta) -> list[Series]:
    """A control plane using a core and its CPU pressure at 10 %; the worker pressured at 50 %."""
    start = dt.timedelta(0)
    modes = {'user': 15.0, 'system': 15.0, 'idle': 15.0, 'iowait': 15.0}
    return [
        *(
            counter('node_cpu_seconds_total', {**_exporter(CONTROL), 'cpu': '0', 'mode': mode}, {start: slope}, until)
            for mode, slope in modes.items()
        ),
        counter('node_cpu_seconds_total', {**_exporter(WORKER), 'cpu': '0', 'mode': 'user'}, {start: 6.0}, until),
        counter('node_pressure_cpu_waiting_seconds_total', _exporter(CONTROL), {start: 3.0}, until),
        counter('node_pressure_cpu_waiting_seconds_total', _exporter(WORKER), {start: 15.0}, until),
    ]


def cpu(group: Group) -> Iterator[Case]:
    """A control plane's CPU and its pressure beside a worker's; and the legacy cluster's alone."""
    until = _minutes(40)
    at = _minutes(20)
    inputs = _cpu_inputs(until)
    yield Case(
        'steady',
        inputs,
        samples=[
            Sample(at, group.record('node_cpu_used'), [({'node': CONTROL}, 1.0), ({'node': WORKER}, 0.2)]),
            *(
                Sample(at, record, [({'node': CONTROL}, 0.1), ({'node': WORKER}, 0.5)])
                for record in sorted(group.records)
                if 'pressure' in record
            ),
        ],
    )
    yield Case("the legacy cluster's nodes alone", _legacy(inputs), samples=_empty(group, at))


def memory(group: Group) -> Iterator[Case]:
    """A control plane's available memory dipping for one scrape; its API server stalled for memory; and the legacy cluster's alone.

    Each node's own pressure, and that of a container beside the API server,
    stand at 10 % on the control plane whose API server never waits, and at 0
    on the one whose API server waits a tenth of the time.
    """
    until = _minutes(30)
    start = dt.timedelta(0)
    dip = _minutes(10)
    gib = 2**30
    stalled = conventions.CLOUD_NODES[1]
    waited = 'container_pressure_memory_stalled_seconds_total'
    inputs = [
        series(
            'node_memory_MemAvailable_bytes',
            _exporter(CONTROL),
            {start: 2 * gib, dip: gib / 2, dip + SCRAPE_INTERVAL: 2 * gib},
            until,
        ),
        series('node_memory_MemAvailable_bytes', _exporter(WORKER), {start: 4 * gib}, until),
        *(
            counter(metric, labels, {start: slope}, until)
            for node, others, apiserver in ((CONTROL, 3.0, 0.0), (stalled, 0.0, 3.0))
            for metric, labels, slope in (
                ('node_pressure_memory_stalled_seconds_total', _exporter(node), others),
                (waited, _pod(node, 'kube-system', 'coredns-0', container='coredns'), others),
                (waited, _pod(node, 'kube-system', f'kube-apiserver-{node}', container='kube-apiserver'), apiserver),
            )
        ),
    ]
    yield Case(
        'a dip in available memory',
        inputs,
        samples=[
            Sample(
                dip - MARGIN,
                group.record('node_memory_available'),
                [({'node': CONTROL}, 2 * gib), ({'node': WORKER}, 4 * gib)],
            ),
            Sample(
                dip + 2 * MARGIN,
                group.record('node_memory_available'),
                [({'node': CONTROL}, gib / 2), ({'node': WORKER}, 4 * gib)],
            ),
            Sample(
                dip + 2 * MARGIN,
                group.record('apiserver_memory_pressure_full'),
                [({'node': CONTROL}, 0), ({'node': stalled}, 0.1)],
            ),
        ],
    )
    yield Case("the legacy cluster's nodes alone", _legacy(inputs), samples=_empty(group, dip))


def _disk_inputs(until: dt.timedelta) -> list[Series]:
    """A control plane's boot volume and its second volume written, and its I/O pressure at 5 %.

    The worker's pressure is 20 % throughout.
    """
    start = dt.timedelta(0)
    boot, other = {**_exporter(CONTROL), 'device': 'sda'}, {**_exporter(CONTROL), 'device': 'sdb'}
    return [
        counter('node_disk_writes_completed_total', boot, {start: 1500.0}, until),
        counter('node_disk_writes_completed_total', other, {start: 3000.0}, until),
        counter('node_disk_written_bytes_total', boot, {start: 30e6}, until),
        counter('node_disk_written_bytes_total', other, {start: 90e6}, until),
        counter('node_disk_write_time_seconds_total', boot, {start: 7.5}, until),
        counter('node_disk_write_time_seconds_total', other, {start: 30.0}, until),
        counter('node_disk_io_time_weighted_seconds_total', boot, {start: 15.0}, until),
        counter('node_disk_io_time_weighted_seconds_total', other, {start: 30.0}, until),
        counter('node_pressure_io_waiting_seconds_total', _exporter(CONTROL), {start: 1.5}, until),
        counter('node_pressure_io_waiting_seconds_total', _exporter(WORKER), {start: 6.0}, until),
        counter('node_pressure_io_stalled_seconds_total', _exporter(CONTROL), {start: 0.75}, until),
        # etcd's own: ten WAL fsyncs and five commits a second, and 0.2 MB/s
        # of WAL.
        *(
            counter(metric, {JOB_LABEL: ETCD_JOB, 'node': CONTROL}, {start: slope}, until)
            for metric, slope in (
                ('etcd_disk_wal_fsync_duration_seconds_count', 300.0),
                ('etcd_disk_backend_commit_duration_seconds_count', 150.0),
                ('etcd_disk_wal_write_bytes_total', 6e6),
            )
        ),
    ]


#: OCI's series step: a sample a minute.
OCI_STEP = dt.timedelta(minutes=1)


def _oci_inputs(throttled: dt.timedelta, until: dt.timedelta) -> list[Series]:
    """A control plane's boot volume throttled for one minute at `throttled`, and its node volume throttled throughout."""
    start = dt.timedelta(0)

    def volume(name: str) -> dict[str, str]:
        return {'node': CONTROL, 'volume': name}

    def oci(metric: str, labels: Labels, points: Mapping[dt.timedelta, Point]) -> Series:
        return series(f'{conventions.OCI_BLOCKSTORE_METRICS}_{metric}', labels, points, until, OCI_STEP)

    return [
        oci('VolumeThrottledIOs', volume(conventions.BOOT_VOLUME), {start: 0, throttled: 5, throttled + OCI_STEP: 0}),
        oci('VolumeThrottledIOs', volume('hath-cache'), {start: 7}),
        oci('VolumeGuaranteedIOPS', volume(conventions.BOOT_VOLUME), {start: 3000}),
        oci('VolumeGuaranteedThroughput', volume(conventions.BOOT_VOLUME), {start: 24}),
    ]


def disk(group: Group) -> Iterator[Case]:
    """The boot volume read apart from the node's other volumes, and its writes other than etcd's; OCI's throttling.

    The throttled minute is read for as long as the window holds it, and a
    volume other than a boot volume is read on its own.
    """
    until = _minutes(40)
    at = _minutes(20)
    node = {'node': CONTROL}
    yield Case(
        'steady',
        _disk_inputs(until),
        samples=[
            Sample(at, group.record('boot_volume_write_iops'), [(node, 50)]),
            Sample(at, group.record('boot_volume_write_bytes'), [(node, 1e6)]),
            Sample(at, group.record('boot_volume_write_latency'), [(node, 0.005)]),
            Sample(at, group.record('boot_volume_io_in_flight'), [(node, 0.5)]),
            Sample(at, group.record('node_io_pressure_some'), [(node, 0.05), ({'node': WORKER}, 0.2)]),
            Sample(at, group.record('node_io_pressure_full'), [(node, 0.025)]),
            Sample(at, group.record('boot_volume_other_write_iops'), [(node, 35)]),
            Sample(at, group.record('boot_volume_other_write_bytes'), [(node, 0.8e6)]),
        ],
    )
    window = readings.OCI_WINDOW
    throttled = window + _minutes(10)
    oci_until = throttled + window + _minutes(10)
    boot = {'node': CONTROL, 'volume': conventions.BOOT_VOLUME}
    hath = {'node': CONTROL, 'volume': 'hath-cache'}
    held = 7 * (window // OCI_STEP)
    yield Case(
        'a boot volume throttled for a minute',
        _oci_inputs(throttled, oci_until),
        interval=OCI_STEP,
        samples=[
            Sample(throttled - MARGIN, group.record('volume_throttled_ios'), [(boot, 0), (hath, held)]),
            Sample(throttled + _minutes(10), group.record('volume_throttled_ios'), [(boot, 5), (hath, held)]),
            Sample(throttled + window + 2 * MARGIN, group.record('volume_throttled_ios'), [(boot, 0), (hath, held)]),
            Sample(throttled, group.record('volume_guaranteed_iops'), [(boot, 3000)]),
            Sample(throttled, group.record('volume_guaranteed_throughput'), [(boot, 24)]),
        ],
    )
    yield Case(
        "the legacy cluster's nodes and volumes alone",
        _legacy([*_disk_inputs(until), *_oci_inputs(_minutes(30), until)]),
        samples=_empty(group, _minutes(31)),
    )


def network(group: Group) -> Iterator[Case]:
    """A control plane's bond and its member link, KubeSpan, a dummy and a pod's link; another's bond; the worker's link.

    The bond carries what its member does, so the uplink is read by the bond.
    etcd's peers and each node's Cilium agent's probes of every node's host
    stand for KubeSpan's paths: a path that missed a probe reads as down, an
    agent its scrape missed, or one that publishes no count, reads as its
    paths down, and a path not yet probed (`unknown`) and a health endpoint
    that missed one (`type="endpoint"`) read as nothing. And the legacy
    cluster's series alone.
    """
    until = _minutes(30)
    at = _minutes(20)
    start = dt.timedelta(0)

    # The second control plane's bond has a member the Ethernet names do not
    # cover, so only the bond reads its traffic.
    peers = conventions.CLOUD_NODES[1]

    def link(device: str, node: str = CONTROL) -> dict[str, str]:
        return {**_exporter(node), 'device': device}

    slopes = [
        (link('bond0'), 'receive', 30e6),
        (link('bond0'), 'transmit', 15e6),
        (link('enp0s6'), 'receive', 30e6),
        (link('enp0s6'), 'transmit', 15e6),
        (link(readings.KUBESPAN), 'receive', 6e6),
        (link(readings.KUBESPAN), 'transmit', 3e6),
        (link('dummy0'), 'receive', 3e6),
        (link('dummy0'), 'transmit', 3e6),
        (link('lxc0a1b2c'), 'receive', 3e6),
        (link('lxc0a1b2c'), 'transmit', 3e6),
        (link('ens18', WORKER), 'receive', 3e6),
        (link('ens18', WORKER), 'transmit', 3e6),
        (link('bond0', peers), 'receive', 6e6),
        (link('bond0', peers), 'transmit', 6e6),
    ]
    drops = [(link('bond0'), 1.0), (link('enp0s6'), 0.0), (link(readings.KUBESPAN), 0.0), (link('dummy0'), 5.0)]
    peer = {JOB_LABEL: ETCD_JOB, 'node': CONTROL, 'Local': 'a'}
    blip = at - _minutes(2)
    joining = conventions.CLOUD_NODES[2]
    # An agent that answers its scrape and publishes no count, as one does
    # before its first probe report.
    silent = 'node-silent'

    def agent(node: str) -> dict[str, str]:
        return {JOB_LABEL: CILIUM_AGENT_JOB, 'node': node, 'instance': f'{node}.internal:9962'}

    def paths(node: str, kind: str, status: str, points: Mapping[dt.timedelta, Point]) -> Series:
        return series(readings.NODE_HEALTH, {**agent(node), 'type': kind, 'status': status}, points, until)

    inputs = [
        *(
            counter(f'node_network_{direction}_bytes_total', labels, {start: slope}, until)
            for labels, direction, slope in slopes
        ),
        *(
            counter(f'node_network_{direction}_drop_total', labels, {start: slope}, until)
            for labels, slope in drops
            for direction in ('receive', 'transmit')
        ),
        series('etcd_network_active_peers', {**peer, 'Remote': 'b'}, {start: 1}, until),
        series(
            'etcd_network_active_peers', {**peer, 'Remote': 'c'}, {start: 1, blip: 0, blip + SCRAPE_INTERVAL: 1}, until
        ),
        *(_server_id(member, until) for member in ('a', 'b', 'c')),
        *(series('up', agent(node), {start: 1}, until) for node in (CONTROL, peers, joining, silent)),
        paths(CONTROL, 'node', 'unreachable', {start: 0}),
        paths(CONTROL, 'node', 'reachable', {start: 8}),
        paths(CONTROL, 'endpoint', 'unreachable', {start: 2}),
        paths(peers, 'node', 'unreachable', {start: 0, blip: 2, blip + SCRAPE_INTERVAL: 0}),
        paths(joining, 'node', 'unreachable', {start: 0}),
        paths(joining, 'node', 'unknown', {start: 2}),
        # The worker's agent stops answering its scrape: its counts go stale
        # and its `up` reads 0.
        series('up', agent(WORKER), {start: 1, blip: 0}, until),
        paths(WORKER, 'node', 'unreachable', {start: 0, blip: STALE}),
    ]
    node = {'node': CONTROL}
    worker = {'node': WORKER}
    yield Case(
        'nodes moving traffic',
        inputs,
        samples=[
            Sample(at, group.record('node_network_bytes'), [(node, 1.5e6), ({'node': peers}, 0.4e6), (worker, 0.2e6)]),
            Sample(
                at,
                group.record('node_link_bytes'),
                [
                    ({**node, 'device': 'bond0'}, 1.5e6),
                    ({**node, 'device': 'enp0s6'}, 1.5e6),
                    ({**node, 'device': readings.KUBESPAN}, 0.3e6),
                    ({**worker, 'device': 'ens18'}, 0.2e6),
                    ({'node': peers, 'device': 'bond0'}, 0.4e6),
                ],
            ),
            Sample(
                at,
                group.record('node_link_drops'),
                [
                    ({**node, 'device': 'bond0'}, 20),
                    ({**node, 'device': 'enp0s6'}, 0),
                    ({**node, 'device': readings.KUBESPAN}, 0),
                ],
            ),
            Sample(at, group.record('etcd_active_peers'), [({**node, 'Remote': 'b'}, 1), ({**node, 'Remote': 'c'}, 0)]),
            Sample(
                at,
                group.record('kubespan_paths_reachable'),
                [(node, 1), ({'node': peers}, 0), ({'node': joining}, 1), (worker, 0), ({'node': silent}, 0)],
            ),
        ],
    )
    yield Case("the legacy cluster's nodes alone", _legacy(inputs), samples=_empty(group, at))
    yield _replaced_member(group)


def _server_id(member: str, until: dt.timedelta, points: Mapping[dt.timedelta, Point] | None = None) -> Series:
    """A member's own report of its ID, `member`, on its listener."""
    labels = {JOB_LABEL: ETCD_JOB, 'node': f'node-{member}', 'server_id': member}
    return series('etcd_server_id', labels, points or {dt.timedelta(0): 1}, until)


def _replaced_member(group: Group) -> Case:
    """A peer replaced: the old member's series stays on the survivor at 0, and only members that report count.

    etcd deletes no peer's series when the peer is removed, so the old
    member's lingers for as long as the survivor's process runs.
    """
    until = _minutes(40)
    start = dt.timedelta(0)
    down, replaced = _minutes(8), _minutes(11)
    peer = {JOB_LABEL: ETCD_JOB, 'node': CONTROL, 'Local': 'a'}
    inputs = [
        series('etcd_network_active_peers', {**peer, 'Remote': 'b'}, {start: 1}, until),
        series('etcd_network_active_peers', {**peer, 'Remote': 'c0'}, {start: 1, down: 0}, until),
        series('etcd_network_active_peers', {**peer, 'Remote': 'c1'}, {replaced: 1}, until),
        _server_id('a', until),
        _server_id('b', until),
        _server_id('c0', until, {start: 1, down: STALE}),
        _server_id('c1', until, {replaced: 1}),
    ]
    node = {'node': CONTROL}

    def peers(*members: str) -> list[tuple[Labels, float]]:
        return [({**node, 'Remote': member}, 1) for member in members]

    return Case(
        'a peer replaced',
        inputs,
        samples=[
            Sample(down - MARGIN, group.record('etcd_active_peers'), peers('b', 'c0')),
            Sample(_minutes(35), group.record('etcd_active_peers'), peers('b', 'c1')),
        ],
    )


#: The image of a pod's sandbox, which `cAdvisor` reports under the pod with no
#: container, beside the pod's own control group.
PAUSE = 'registry.k8s.io/pause:3.10.1'


def _pod(
    node: str, namespace: str, name: str, container: str | None = None, image: str | None = None
) -> dict[str, str]:
    """The labels of a `cAdvisor` series of a pod: its own control group, or one of its containers', or its sandbox's."""
    labels = {JOB_LABEL: KUBELET_JOB, 'node': node, 'namespace': namespace, 'pod': name}
    return labels | ({'container': container} if container else {}) | ({'image': image} if image else {})


def _limits(
    name: str, resource: str, points: Mapping[dt.timedelta, Point], until: dt.timedelta, namespace: str = 'blog'
) -> Series:
    """kube-state-metrics' limit of a pod's one container on the control plane."""
    labels = {
        JOB_LABEL: KUBE_STATE_METRICS_JOB,
        'node': CONTROL,
        'namespace': namespace,
        'pod': name,
        'container': 'app',
        'resource': resource,
    }
    return series('kube_pod_container_resource_limits', labels, points, until)


def _phase(
    name: str, phase: str, points: Mapping[dt.timedelta, Point], until: dt.timedelta, namespace: str = 'blog'
) -> Series:
    """kube-state-metrics' series of a pod's phase: 1 where the pod is in it."""
    labels = {JOB_LABEL: KUBE_STATE_METRICS_JOB, 'namespace': namespace, 'pod': name, 'phase': phase}
    return series('kube_pod_status_phase', labels, points, until)


def _scheduled(
    name: str,
    points: Mapping[dt.timedelta, float],
    until: dt.timedelta,
    namespace: str = 'blog',
    publisher: Labels = KSM,
    stops: dt.timedelta | None = None,
    uid: str | None = None,
) -> list[Series]:
    """kube-state-metrics' series of a pod's `PodScheduled` condition, one per status: `points` are the true one's.

    `publisher` is the target that scrapes them, and `uid` the pod's, one of
    its name by default. Where `stops` is given, each series gets a stale
    marker there and no sample after it.
    """
    labels = {**publisher, 'namespace': namespace, 'pod': name, 'uid': uid or f'uid-{name}'}
    statuses: dict[str, dict[dt.timedelta, Point]] = {
        'true': dict[dt.timedelta, Point](points),
        'false': {at: 1 - point for at, point in points.items()},
        'unknown': dict.fromkeys(points, 0.0),
    }
    if stops is not None:
        for status in statuses.values():
            status[stops] = STALE
    return [
        series('kube_pod_status_scheduled', {**labels, 'condition': condition}, status, until)
        for condition, status in statuses.items()
    ]


def load_classes(group: Group) -> Iterator[Case]:
    """Two control planes, one running a workload and Envoy beside the platform, one running neither; a rollout; and the legacy cluster's.

    Each pod is reported by its own control group, which the readings read,
    and by its containers' and its sandbox's, which they do not. A pod left
    unscheduled is read through a move of kube-state-metrics.
    """
    until = _minutes(30)
    at = _minutes(20)
    start = dt.timedelta(0)
    mib = 2**20
    other = conventions.CLOUD_NODES[1]
    slice_pods = ('kube-apiserver', 'kube-controller-manager', 'kube-scheduler')
    apiserver, manager, scheduler = (_pod(CONTROL, 'kube-system', f'{name}-{CONTROL}') for name in slice_pods)
    envoy = _pod(CONTROL, 'kube-system', 'cilium-envoy-x')
    blog = _pod(CONTROL, 'blog', 'blog-0')
    other_apiserver = _pod(other, 'kube-system', f'kube-apiserver-{other}')
    # Cores used, as a step's CPU seconds: a core is 30.
    cpu = [
        (apiserver, 7.5),
        (manager, 3.75),
        (scheduler, 3.75),
        (_pod(CONTROL, 'kube-system', 'cilium-agent-x'), 15.0),
        (envoy, 3.75),
        (blog, 3.75),
        (_pod(CONTROL, 'blog', 'blog-0', container='app'), 3.75),
        (_pod(CONTROL, 'blog', 'blog-0', image=PAUSE), 3.75),
        (_pod(CONTROL, conventions.MONITORING_NAMESPACE, 'node-exporter-x'), 1.5),
        (other_apiserver, 3.75),
    ]
    memory = [
        (apiserver, 1024 * mib),
        (manager, 64 * mib),
        (scheduler, 64 * mib),
        (envoy, 128 * mib),
        (blog, 256 * mib),
        (_pod(CONTROL, 'blog', 'blog-0', container='app'), 256 * mib),
        (_pod(CONTROL, 'blog', 'blog-0', image=PAUSE), 1 * mib),
        (other_apiserver, 512 * mib),
    ]
    # Bytes written, a step's: 3 MB is 0.1 MB/s.
    writes = [
        (apiserver, 3e6),
        (envoy, 0.0),
        (blog, 3e6),
        (_pod(CONTROL, 'blog', 'blog-0', container='app'), 3e6),
        (_pod(CONTROL, 'blog', 'blog-0', image=PAUSE), 3e6),
        (other_apiserver, 0.0),
    ]
    etcd = {node: {JOB_LABEL: ETCD_JOB, 'node': node} for node in (CONTROL, other)}
    inputs = [
        counter('node_cpu_seconds_total', {**_exporter(CONTROL), 'cpu': '0', 'mode': 'user'}, {start: 30.0}, until),
        counter('node_cpu_seconds_total', {**_exporter(CONTROL), 'cpu': '0', 'mode': 'system'}, {start: 15.0}, until),
        counter('node_cpu_seconds_total', {**_exporter(CONTROL), 'cpu': '0', 'mode': 'idle'}, {start: 15.0}, until),
        counter('node_cpu_seconds_total', {**_exporter(other), 'cpu': '0', 'mode': 'user'}, {start: 15.0}, until),
        *(counter('process_cpu_seconds_total', labels, {start: 7.5}, until) for labels in etcd.values()),
        *(counter('container_cpu_usage_seconds_total', labels, {start: slope}, until) for labels, slope in cpu),
        series('node_memory_MemTotal_bytes', _exporter(CONTROL), {start: 8192 * mib}, until),
        series('node_memory_MemAvailable_bytes', _exporter(CONTROL), {start: 5120 * mib}, until),
        series('node_memory_MemTotal_bytes', _exporter(other), {start: 8192 * mib}, until),
        series('node_memory_MemAvailable_bytes', _exporter(other), {start: 6144 * mib}, until),
        *(series('process_resident_memory_bytes', labels, {start: 128 * mib}, until) for labels in etcd.values()),
        *(series('container_memory_working_set_bytes', labels, {start: value}, until) for labels, value in memory),
        counter('node_disk_written_bytes_total', {**_exporter(CONTROL), 'device': 'sda'}, {start: 30e6}, until),
        counter('node_disk_written_bytes_total', {**_exporter(other), 'device': 'sda'}, {start: 3e6}, until),
        counter('etcd_disk_wal_write_bytes_total', etcd[CONTROL], {start: 6e6}, until),
        counter('etcd_disk_wal_write_bytes_total', etcd[other], {start: 1.5e6}, until),
        *(counter('container_fs_writes_bytes_total', labels, {start: slope}, until) for labels, slope in writes),
        _limits('blog-0', 'cpu', {start: 0.25}, until),
        _limits('blog-1', 'cpu', {start: 0.25}, until),
        _limits('blog-0', 'memory', {start: 256 * mib}, until),
        _limits('blog-1', 'memory', {start: 256 * mib}, until),
        _limits('cilium-agent-x', 'cpu', {start: 1.0}, until, 'kube-system'),
        _phase('blog-0', 'Running', {start: 1}, until),
        _phase('blog-1', 'Running', {start: 1}, until),
        _phase('cilium-agent-x', 'Running', {start: 1}, until, 'kube-system'),
    ]

    def by_class(node: str, **values: float) -> list[tuple[Labels, float]]:
        return [({'node': node, readings.CLASS_LABEL: name.replace('_', '-')}, value) for name, value in values.items()]

    yield Case(
        'a control plane with a workload beside one with none',
        inputs,
        samples=[
            Sample(
                at,
                group.record('load_class_cpu'),
                [
                    *by_class(CONTROL, control_plane=0.75, workloads=0.25, platform=0.5),
                    *by_class(other, control_plane=0.375, workloads=0, platform=0.125),
                ],
            ),
            Sample(
                at,
                group.record('load_class_memory'),
                [
                    *by_class(CONTROL, control_plane=1280 * mib, workloads=384 * mib, platform=1408 * mib),
                    *by_class(other, control_plane=640 * mib, workloads=0, platform=1408 * mib),
                ],
            ),
            Sample(
                at,
                group.record('load_class_io'),
                [
                    *by_class(CONTROL, control_plane=0.3e6, workloads=0.1e6, platform=0.6e6),
                    *by_class(other, control_plane=0.05e6, workloads=0, platform=0.05e6),
                ],
            ),
            Sample(at, group.record('workloads_cpu_limits'), [({'node': CONTROL}, 0.5)]),
            Sample(at, group.record('workloads_memory_limits'), [({'node': CONTROL}, 512 * mib)]),
        ],
    )
    # One pod replaced by another at `replaced`, its limit then lowered in
    # place at `resized`, and a Job's pod finished: only the pod that runs
    # holds its limits, at the limit it has now.
    replaced = _minutes(5)
    resized = _minutes(10)
    gone: dict[dt.timedelta, Point] = {start: 1, replaced: STALE}
    rollout = [
        _limits('blog-old', 'cpu', {start: 0.25, replaced: STALE}, until),
        _limits('blog-old', 'memory', {start: 256 * mib, replaced: STALE}, until),
        _phase('blog-old', 'Running', gone, until),
        _limits('blog-new', 'cpu', {replaced: 0.25, resized: 0.125}, until),
        _limits('blog-new', 'memory', {replaced: 256 * mib}, until),
        _phase('blog-new', 'Running', {replaced: 1}, until),
        _limits('backup-x', 'cpu', {start: 0.3}, until),
        _limits('backup-x', 'memory', {start: 128 * mib}, until),
        _phase('backup-x', 'Succeeded', {start: 1}, until),
        _phase('backup-x', 'Running', {start: 0}, until),
    ]
    yield Case(
        'a rollout beside a finished Job',
        rollout,
        samples=[
            *(
                Sample(time, group.record('workloads_cpu_limits'), [({'node': CONTROL}, 0.25)])
                for time in (replaced - MARGIN, replaced + 2 * MARGIN)
            ),
            Sample(resized + 2 * MARGIN, group.record('workloads_cpu_limits'), [({'node': CONTROL}, 0.125)]),
            Sample(replaced + 2 * MARGIN, group.record('workloads_memory_limits'), [({'node': CONTROL}, 256 * mib)]),
        ],
    )
    # One pod the scheduler never places, beside one it placed at once.
    scheduling = [
        *_scheduled('blog-pending', {start: 0}, until),
        *_scheduled('blog-0', {start: 1}, until),
    ]
    yield Case(
        'a pod left unscheduled beside a scheduled one',
        scheduling,
        samples=[
            Sample(
                _minutes(10),
                group.record('pods_unscheduled'),
                [({'namespace': 'blog', 'pod': 'blog-pending'}, 1), ({}, 0)],
            ),
        ],
    )
    # kube-state-metrics moves to a new pod while a pod stays unscheduled: the
    # pod is read through the gap, and through the window's start passing
    # over the gap a window later, when the old pod's series is all there is
    # to read it there by. Beside it a scheduled pod is deleted as
    # kube-state-metrics moves and created again under its name, with another
    # `uid`, never scheduled: it is read once a whole window of the new pod
    # has passed, and not by the series of the pod before it.
    window = _window('pods_unscheduled')
    moves = _minutes(10)
    back = moves + RESTART
    pending = ({'namespace': 'blog', 'pod': 'blog-pending'}, 1.0)
    again = ({'namespace': 'blog', 'pod': 'blog-1'}, 1.0)
    yield Case(
        'kube-state-metrics moves to a new pod while a pod stays unscheduled, and a pod is created again under its name',
        [
            *_scheduled('blog-pending', {start: 0}, until, stops=moves),
            *_scheduled('blog-pending', {back: 0}, until, publisher=MOVED),
            *_scheduled('blog-1', {start: 1}, until, stops=moves),
            *_scheduled('blog-1', {back: 0}, until, publisher=MOVED, uid='uid-blog-1-again'),
        ],
        samples=[
            Sample(
                time,
                group.record('pods_unscheduled'),
                [pending, *([again] if time >= back + window else []), ({}, 0)],
            )
            for time in (
                moves + EVALUATION_INTERVAL * k
                for k in range((window + RESTART + 2 * SCRAPE_INTERVAL) // EVALUATION_INTERVAL + 1)
            )
        ],
    )
    yield Case("the legacy cluster's nodes alone", _legacy([*inputs, *rollout, *scheduling]), samples=_empty(group, at))


def api_server(group: Group) -> Iterator[Case]:
    """Requests read by verb, a watch apart, while one of two API servers answers its scrape; and the legacy cluster's alone."""
    until = _minutes(30)
    at = _minutes(20)
    start = dt.timedelta(0)
    labels = {JOB_LABEL: APISERVER_JOB, 'instance': '10.0.1.11:6443'}
    inputs = [
        series('up', labels, {start: 1}, until),
        series('up', {**labels, 'instance': '10.0.1.12:6443'}, {start: 0}, until),
        *_histogram(
            'apiserver_request_duration_seconds', {**labels, 'verb': 'GET'}, {start: _bucketed('0.128')}, until
        ),
        *_histogram(
            'apiserver_request_duration_seconds', {**labels, 'verb': 'WATCH'}, {start: _bucketed('+Inf')}, until
        ),
    ]
    yield Case(
        'reads and a watch',
        inputs,
        samples=[
            Sample(at, group.record('apiserver_request_p99'), [({'verb': 'GET'}, _p99(0.064, 0.128))]),
            Sample(at, group.record('apiserver_answering'), [({}, 1)]),
        ],
    )
    yield Case("the legacy cluster's API server alone", _legacy(inputs), samples=_empty(group, at))


type Family = Callable[[Group], Iterator[Case]]
"""A declared group's cases."""


# -- An application's scrape ---------------------------------------------------------


def _application_targets(group: Group) -> Iterator[Case]:
    """The application's job reporting, its target's scrape failing, and no target of it ever reporting.

    The job is the one the group's `ScrapeTargetDown` watches, read off the
    declared rule. A cloud node's kubelet reports throughout, since the alert
    holds back while no target of a cloud node answers.
    """
    rule = group.rule(TARGET_DOWN)
    job = rule['labels'][JOB_LABEL]
    instance = {JOB_LABEL: job, 'instance': '10.0.0.1:9000'}
    pending = TARGET_DOWN_PENDING
    until = _minutes(20)
    start = dt.timedelta(0)
    stops = _minutes(5)
    elsewhere = series(
        'up',
        {JOB_LABEL: KUBELET_JOB, 'instance': '10.0.0.2:10250', 'node': conventions.CLOUD_NODES[0]},
        {start: 1},
        until,
    )

    def quiet(*at: dt.timedelta) -> list[Check]:
        return [Check(time, TARGET_DOWN) for time in at]

    yield Case(
        f'{job}: the target reports',
        [elsewhere, series('up', instance, {start: 1}, until)],
        quiet(stops + pending + MARGIN, until - MARGIN),
    )
    yield Case(
        f"{job}: the target's scrape fails",
        [elsewhere, series('up', instance, {start: 1, stops: 0}, until)],
        [
            *quiet(stops + pending - MARGIN),
            Check(stops + pending + MARGIN, TARGET_DOWN, [Alert(rule, {JOB_LABEL: job}, job)]),
        ],
    )
    yield Case(
        f'{job}: no target ever reports',
        [elsewhere],
        [*quiet(pending - MARGIN), Check(pending + MARGIN, TARGET_DOWN, [Alert(rule, {JOB_LABEL: job}, job)])],
    )


def scraped_family(own: Callable[[Group], Iterator[Case]]) -> Family:
    """The family of a group an application declares through `scraped`: its job's target cases, then its alerts' own."""

    def cases(group: Group) -> Iterator[Case]:
        yield from _application_targets(group)
        yield from own(group)

    return cases


#: The labels the portal's series carry beside their own, as its scrape writes them.
PORTAL_TARGET = {JOB_LABEL: authelia.METRICS.job, 'instance': '10.0.0.1:9959'}


def _event_cases(rule: Rule, metric: str, event: Labels, other: Labels) -> Iterator[Case]:
    """An alert on single events: none in a window, and one, whose labelled counter first appears with it.

    `client_golang` creates a labelled counter at its first count, so the
    event's series starts there, and whether `increase` counts that first
    sample is vmalert's answer. `other` is a series of the same counter whose
    counts are no event, rising throughout.
    """
    alert = rule['alert']
    window = authelia.EVENT_WINDOW
    at = window + _minutes(5)
    until = at + window + _minutes(5)
    beside = counter(metric, {**PORTAL_TARGET, **other}, {dt.timedelta(0): 1}, until)
    yield Case(f'{alert}: no event', [beside], [Check(at, alert), Check(until, alert)])
    yield Case(
        f'{alert}: one event',
        [beside, series(metric, {**PORTAL_TARGET, **event}, {at: 1}, until)],
        [
            Check(at - MARGIN, alert),
            Check(at + MARGIN, alert, [Alert(rule, count=1)]),
            Check(at + window + MARGIN, alert),
        ],
    )


def _sign_in_cases(rule: Rule) -> Iterator[Case]:
    """`MAX_RETRIES` failures within `FIND_TIME`, one more, and one account failing on through its ban.

    The failures land in two scrapes a step apart, inside one find window.
    The last case's account fails `MAX_RETRIES` times and is banned, and its
    next attempt is counted under `banned="true"`, a series that first appears
    with it.
    """
    alert = rule['alert']
    retries = authelia.MAX_RETRIES
    window = authelia.FIND_TIME
    metric = 'authelia_authn'
    unbanned = {**PORTAL_TARGET, 'success': 'false', 'banned': 'false'}
    at = _minutes(10)
    last = at + SCRAPE_INTERVAL
    until = last + window + _minutes(5)

    def failures(count: int) -> Series:
        # Two failed before the case began, and `count` within it.
        return series(metric, unbanned, {dt.timedelta(0): 2, at: 2 + count - 1, last: 2 + count}, until)

    def failed(count: int) -> Alert:
        return Alert(rule, count=count)

    def checks(*firing: Alert) -> list[Check]:
        return [Check(at - MARGIN, alert), Check(last + MARGIN, alert, firing), Check(last + window + MARGIN, alert)]

    yield Case(f'{alert}: as many failures as regulation allows in a window', [failures(retries)], checks())
    yield Case(f'{alert}: one failure more', [failures(retries + 1)], checks(failed(retries + 1)))
    yield Case(
        f'{alert}: an account fails on through its ban',
        [failures(retries), series(metric, {**unbanned, 'banned': 'true'}, {last: 1}, until)],
        checks(failed(retries + 1)),
    )


def _portal(group: Group) -> Iterator[Case]:
    """The portal's own alerts, each crossing its threshold both ways."""
    yield from _event_cases(
        group.rule('PortalServerErrors'),
        'authelia_request',
        {'code': '500', 'method': 'GET'},
        {'code': '200', 'method': 'GET'},
    )
    yield from _sign_in_cases(group.rule('PortalSignInFailures'))
    yield from _event_cases(
        group.rule('PortalSecondFactorFailed'),
        'authelia_authn_second_factor',
        {'success': 'false', 'banned': 'false', 'type': 'totp'},
        {'success': 'true', 'banned': 'false', 'type': 'totp'},
    )


#: The cluster each Gateway's Envoy forwards the canary's route to, its
#: target's, as Envoy names it; `tests/test_apps_authelia.py` holds the rules
#: to the route.
CANARY_CLUSTERS = {
    gateway: f'{conventions.GATEWAY_NAMESPACE}/cilium-gateway-{gateway}/auth-canary_auth-canary-target_8080'
    for gateway in ('internet-gw', 'lan-gw')
}
CANARY_CLUSTER = CANARY_CLUSTERS['internet-gw']

#: Envoy's counts, on a cluster, of the requests its router takes, by what
#: becomes of one: sent on a connection, waiting for one, and with no endpoint
#: to choose (`configuration/upstream/cluster_manager/cluster_stats` in
#: Envoy's documentation at v1.39.5).
SENT = f'{UPSTREAM_REQUESTS}_total'
WAITING = f'{UPSTREAM_REQUESTS}_pending_total'
NO_ENDPOINT = 'envoy_cluster_upstream_cx_none_healthy'


def _taken(
    counts: Mapping[str, Mapping[dt.timedelta, Point]], until: dt.timedelta, cluster: str = CANARY_CLUSTER
) -> list[Series]:
    """The three counts of one Envoy on a cluster, which exist at 0 from the cluster's creation: each of `counts` at its points, the others at 0."""
    never: Mapping[dt.timedelta, Point] = {dt.timedelta(0): 0}
    return [
        series(metric, _cluster(cluster), counts.get(metric, never), until) for metric in (SENT, WAITING, NO_ENDPOINT)
    ]


def _gate(group: Group) -> Iterator[Case]:
    """A request let through to the canary's target, each way the router takes one; and what grows beside a gate that is shut."""
    rule = group.rule('GateOpen')
    alert = rule['alert']
    start = dt.timedelta(0)
    window = _minutes(5)
    at = _minutes(10)
    # The last reading that holds the request ends a window after it, and the
    # alert reads each for as long as `GATE_WINDOW` after.
    resolves = at + window + authelia.GATE_WINDOW
    until = resolves + _minutes(5)
    once: Mapping[dt.timedelta, Point] = {start: 0, at: 1}
    fires = [
        Check(at - MARGIN, alert),
        Check(at + MARGIN, alert, [Alert(rule, count=1)]),
        Check(resolves - MARGIN, alert, [Alert(rule, count=1)]),
        Check(resolves + MARGIN, alert),
    ]
    for name, counts in (
        ('is sent to the target', {SENT: once}),
        ('waits for a connection to a target that never answers', {WAITING: once}),
        ('finds no endpoint of the target', {NO_ENDPOINT: once}),
        ('waits for a connection and is then sent, and counts once', {WAITING: once, SENT: once}),
    ):
        yield Case(f'a request {name}', _taken(counts, until), fires)
    # The other Gateway's runs are refused at the same time: each road's alert is its own.
    home = group.rule('GateOpenAtHome')
    yield Case(
        'a request is let through at home alone',
        [*_taken({}, until), *_taken({SENT: once}, until, CANARY_CLUSTERS['lan-gw'])],
        [
            Check(at - MARGIN, home['alert']),
            Check(at + MARGIN, home['alert'], [Alert(home, count=1)]),
            Check(at + MARGIN, alert),
        ],
    )

    def silent(name: str, inputs: Sequence[Series], end: dt.timedelta) -> Case:
        return Case(name, inputs, [Check(_minutes(minute), alert) for minute in range(1, end // _minutes(1))])

    # A run that passes is a refusal the filter charges to the target's
    # cluster under its code.
    runs = {start: 1.0, **{_minutes(5 * run): 1.0 + run for run in range(1, 7)}}
    until = _minutes(35)
    refused = series(UPSTREAM_REQUESTS, {**_cluster(CANARY_CLUSTER), 'envoy_response_code': '302'}, runs, until)
    yield silent(
        "the canary's runs are refused, which the target's cluster counts by code", [*_taken({}, until), refused], until
    )
    yield silent(
        "the gate's check fails, and nothing is let through",
        [*_taken({}, until), counter(GATE_ERRORS, ENVOY, {start: 1}, until)],
        until,
    )
    yield silent(
        "requests reach the portal and another route's backend",
        [
            *_taken({}, until),
            *(
                one
                for cluster in (GATE_CLUSTER, ROUTE_CLUSTER)
                for one in _taken(dict.fromkeys((SENT, WAITING, NO_ENDPOINT), runs), until, cluster)
            ),
        ],
        until,
    )
    # An Envoy vmagent first reads at `at`. The rule reads a request it takes
    # after that once a window has passed, and never one already in the count
    # of the first reading.
    first: Mapping[dt.timedelta, Point] = {start: None, at: 0, at + _minutes(1): 1}
    yield Case(
        'a request is sent a minute after an Envoy is first read, and is read once a window has passed',
        _taken(dict.fromkeys((SENT, WAITING, NO_ENDPOINT), first), at + 2 * window),
        [Check(at + _minutes(4), alert), Check(at + _minutes(6), alert, [Alert(rule, count=1)])],
    )
    until = at + 3 * window
    counted: Mapping[dt.timedelta, Point] = {start: None, at: 1}
    yield silent(
        'an Envoy is first read with a request already in its count',
        _taken(dict.fromkeys((SENT, WAITING, NO_ENDPOINT), counted), until),
        until,
    )
    # Envoy's scrape stops for longer than the reading's window and resumes
    # with the counts it held, past the hour that read the requests they count.
    for length in (window + SCRAPE_INTERVAL, 4 * window):
        resumes = at + length
        until = resumes + 2 * window
        held: Mapping[dt.timedelta, Point] = {start: 3, at: STALE, resumes: 3}
        yield silent(
            f"Envoy's scrape resumes after {conventions.duration(length)} with the counts it held",
            _taken(dict.fromkeys((SENT, WAITING, NO_ENDPOINT), held), until),
            until,
        )


#: The labels the exporter of hath's readings writes beside its counters' own, as its scrape writes them.
HATH_TARGET = {JOB_LABEL: hath.METRICS.job, 'instance': '10.0.0.1:2021'}

#: hath's counters, and the labels the alerts read them by.
HATH_CONTACTS = 'hath_server_contacts_total'
HATH_FAILURES = 'hath_still_alive_failures_total'
HATH_STARTS = 'hath_start_failures_total'
HATH_REQUESTS = 'hath_requests_total'
HATH_UNANSWERED = {**HATH_TARGET, 'kind': 'no_response'}
HATH_REFUSED = {**HATH_TARGET, 'kind': 'refused'}
HATH_ANSWERED = {**HATH_TARGET, 'kind': 'file', 'code': '200'}
HATH_FORBIDDEN = {**HATH_TARGET, 'kind': 'file', 'code': '403'}

#: The exporter's pod after a restart, which its scrape finds under an address of its own.
HATH_RESTARTED = {**HATH_TARGET, 'instance': '10.0.0.2:2021'}

#: A contact every two minutes, the client's turn, and a request every 30 seconds.
HATH_CONTACT_RATE = 0.25
HATH_REQUEST_RATE = 1.0


def _hath(group: Group) -> Iterator[Case]:
    """hath's alerts: each crossing its threshold, each counter with no series, while the exporter reports and while it does not, and a refused start beside a gap in the scrapes.

    The exporter creates a counter at its first line, so a series of one
    starts with it, and before it the counter has none. A restart of the
    exporter is a pod with an address of its own, whose series start anew,
    after the last pod's are marked stale.
    """
    offline, started, unreachable, traffic = (
        group.rule(name) for name in ('HathOffline', 'HathStartFailed', 'HathServerUnreachable', 'HathNoTraffic')
    )
    names = [rule['alert'] for rule in (offline, started, unreachable, traffic)]
    window, offline_hold, unreachable_hold = hath.CONTACT_WINDOW, hath.OFFLINE_HOLD, hath.UNREACHABLE_HOLD
    zero = dt.timedelta(0)
    until = hath.TRAFFIC_WINDOW + _minutes(30)

    def reporting(value: float = 1) -> Series:
        return series('up', HATH_TARGET, {zero: value}, until)

    def contacts(stop: dt.timedelta | None = None) -> Series:
        return counter(
            HATH_CONTACTS, HATH_TARGET, {zero: HATH_CONTACT_RATE, **({stop: 0} if stop is not None else {})}, until
        )

    def answered(stop: dt.timedelta | None = None) -> Series:
        return counter(
            HATH_REQUESTS, HATH_ANSWERED, {zero: HATH_REQUEST_RATE, **({stop: 0} if stop is not None else {})}, until
        )

    def quiet(*at: dt.timedelta) -> list[Check]:
        return [Check(time, name) for time in at for name in names]

    def served(
        metric: str,
        labels: Labels,
        slopes: Mapping[dt.timedelta, float],
        span: tuple[dt.timedelta, dt.timedelta | None],
        until: dt.timedelta,
    ) -> Series:
        """A counter of one pod of the exporter: no sample before `span` opens, then 0 and the slopes, and stale where it closes."""
        begin, end = span

        def none(steps: int) -> list[str]:
            return [] if not steps else ['_' if steps == 1 else f'_x{steps}']

        last = until if end is None else end - SCRAPE_INTERVAL
        words = [
            *none(begin // SCRAPE_INTERVAL),
            counter(metric, labels, {at - begin: slope for at, slope in slopes.items()}, last - begin).values,
        ]
        if end is not None:
            words += [STALE, *none(until // SCRAPE_INTERVAL - end // SCRAPE_INTERVAL)]
        return Series(metric, labels, ' '.join(words))

    yield Case('hath: contacts and answered requests throughout', [reporting(), contacts(), answered()], quiet(until))
    stop = _minutes(10)
    gone = stop + window + offline_hold
    yield Case(
        'HathOffline: the contacts stop',
        [reporting(), contacts(stop), answered()],
        [
            Check(gone - 2 * MARGIN, offline['alert']),
            Check(gone + 2 * MARGIN, offline['alert'], [Alert(offline)]),
            Check(gone + 2 * MARGIN, unreachable['alert']),
        ],
    )
    yield Case(
        'hath: no counter has a series, and the exporter reports',
        [reporting()],
        [
            Check(offline_hold - MARGIN, offline['alert']),
            Check(offline_hold + MARGIN, offline['alert'], [Alert(offline)]),
            *(Check(until, rule['alert']) for rule in (started, unreachable, traffic)),
        ],
    )
    yield Case('hath: no counter has a series, and the exporter does not report', [reporting(0)], quiet(until))
    refused = _minutes(5)
    refusal = Alert(started, count=1)
    yield Case(
        'HathStartFailed: a start refused',
        [reporting(), contacts(), answered(), series(HATH_STARTS, HATH_TARGET, {refused: 1}, until)],
        [
            Check(refused - MARGIN, started['alert']),
            Check(refused + MARGIN, started['alert'], [refusal]),
            Check(refused + hath.START_WINDOW - MARGIN, started['alert'], [refusal]),
            Check(refused + hath.START_WINDOW + MARGIN, started['alert']),
        ],
    )
    # Both gaps are longer than the window, and end with the same pod read again.
    unread, read_again = _minutes(40), _minutes(70)
    again = read_again + _minutes(10)
    settled = read_again + hath.START_WINDOW + MARGIN
    end = settled + MARGIN
    yield Case(
        'HathStartFailed: a start refused before vmagent stops for a while, and another after it is back',
        [
            series('up', HATH_TARGET, {zero: 1, unread: None, read_again: 1}, end),
            series(HATH_STARTS, HATH_TARGET, {refused: 1, unread: None, read_again: 1, again: 2}, end),
        ],
        [
            *(Check(at, started['alert']) for at in (read_again + MARGIN, again - MARGIN)),
            # The window opens inside the gap, so its count holds the first too.
            Check(again + MARGIN, started['alert'], [Alert(started, count=2)]),
            Check(settled, started['alert'], [refusal]),
        ],
    )
    yield Case(
        'HathStartFailed: a start refused before the scrapes fail for a while, and another while they do',
        [
            series('up', HATH_TARGET, {zero: 1, unread: 0, read_again: 1}, end),
            series(HATH_STARTS, HATH_TARGET, {refused: 1, unread: STALE, read_again: 2}, end),
        ],
        [
            Check(read_again + MARGIN, started['alert'], [Alert(started, count=2)]),
            Check(settled, started['alert']),
        ],
    )
    yield Case(
        "HathStartFailed: a start refused on each side of a restart of the exporter's container, which counts anew under the same labels",
        [
            series('up', HATH_TARGET, {zero: 1}, end),
            series(HATH_STARTS, HATH_TARGET, {refused: 1, unread: STALE, again: 1}, end),
        ],
        [Check(again - MARGIN, started['alert']), Check(again + MARGIN, started['alert'], [refusal])],
    )
    unanswered = counter(HATH_FAILURES, HATH_UNANSWERED, {stop: HATH_CONTACT_RATE}, until)
    # Every call of the window unanswered, at the contact rate.
    calls = Alert(unreachable, count=window // SCRAPE_INTERVAL * HATH_CONTACT_RATE)
    lost = stop + window + unreachable_hold
    yield Case(
        'HathServerUnreachable: the network answers no call',
        [reporting(), contacts(stop), answered(), unanswered],
        [
            Check(lost - 2 * MARGIN, unreachable['alert']),
            Check(lost + 2 * MARGIN, unreachable['alert'], [calls]),
            Check(until, offline['alert']),
        ],
    )
    yield Case(
        'HathOffline: the contacts stop, and the network refuses the calls',
        [
            reporting(),
            contacts(stop),
            answered(),
            counter(HATH_FAILURES, HATH_REFUSED, {stop: HATH_CONTACT_RATE}, until),
        ],
        [
            Check(gone - 2 * MARGIN, offline['alert']),
            Check(gone + 2 * MARGIN, offline['alert'], [Alert(offline)]),
            Check(until, unreachable['alert']),
        ],
    )
    yield Case(
        'HathServerUnreachable: no contact has a series, and calls go unanswered',
        [reporting(), counter(HATH_FAILURES, HATH_UNANSWERED, {zero: HATH_CONTACT_RATE}, until)],
        [
            Check(unreachable_hold - MARGIN, unreachable['alert']),
            Check(unreachable_hold + 2 * MARGIN, unreachable['alert'], [calls]),
        ],
    )
    idle = stop + hath.TRAFFIC_WINDOW
    yield Case(
        'HathNoTraffic: the requests stop',
        [reporting(), contacts(), answered(stop)],
        [
            Check(idle - 2 * MARGIN, traffic['alert']),
            Check(idle + 2 * MARGIN, traffic['alert'], [Alert(traffic)]),
        ],
    )
    yield Case(
        'HathNoTraffic: the requests answered 200 stop, and refused ones go on',
        [
            reporting(),
            contacts(),
            answered(stop),
            counter(HATH_REQUESTS, HATH_FORBIDDEN, {zero: HATH_REQUEST_RATE}, until),
        ],
        [
            Check(idle - 2 * MARGIN, traffic['alert']),
            Check(idle + 2 * MARGIN, traffic['alert'], [Alert(traffic)]),
        ],
    )
    # The exporter reports through its first window but for an absence
    # `ScrapeTargetDown` leaves unreported.
    read = hath.TRAFFIC_WINDOW - TARGET_DOWN_PENDING
    yield Case(
        "HathNoTraffic: no request has a series, through the exporter's first window and after it",
        [reporting(), contacts()],
        [Check(read - MARGIN, traffic['alert']), Check(read + MARGIN, traffic['alert'], [Alert(traffic)])],
    )
    restart, away = _minutes(60), _minutes(2)
    back = restart + away
    later = restart + hath.TRAFFIC_WINDOW + _minutes(10)
    yield Case(
        'HathNoTraffic: the requests stop, and the exporter restarts while it fires',
        [
            series('up', HATH_TARGET, {zero: 1, restart: STALE}, later),
            served(HATH_CONTACTS, HATH_TARGET, {zero: HATH_CONTACT_RATE}, (zero, restart), later),
            served(HATH_REQUESTS, HATH_ANSWERED, {zero: HATH_REQUEST_RATE, stop: 0}, (zero, restart), later),
            series('up', HATH_RESTARTED, {back: 1}, later),
            served(HATH_CONTACTS, HATH_RESTARTED, {back: HATH_CONTACT_RATE}, (back, None), later),
        ],
        [
            Check(idle - 2 * MARGIN, traffic['alert']),
            *(
                Check(at, traffic['alert'], [Alert(traffic)])
                for at in (idle + 2 * MARGIN, restart + away / 2, restart + hath.TRAFFIC_WINDOW + away / 2, later)
            ),
        ],
    )
    gone_from, gone_until = _minutes(30), _minutes(66)
    contact, request = gone_until + _minutes(1), gone_until + _minutes(6)
    yield Case(
        'HathNoTraffic: the exporter is away for longer than a restart, and the client serves throughout',
        [
            series('up', HATH_TARGET, {zero: 1, gone_from: STALE}, later),
            served(HATH_CONTACTS, HATH_TARGET, {zero: HATH_CONTACT_RATE}, (zero, gone_from), later),
            served(
                HATH_REQUESTS,
                HATH_ANSWERED,
                {zero: HATH_REQUEST_RATE, gone_from - _minutes(5): 0},
                (zero, gone_from),
                later,
            ),
            series('up', HATH_RESTARTED, {gone_until: 1}, later),
            served(HATH_CONTACTS, HATH_RESTARTED, {contact: HATH_CONTACT_RATE}, (contact, None), later),
            served(
                HATH_REQUESTS, {**HATH_ANSWERED, **HATH_RESTARTED}, {request: HATH_REQUEST_RATE}, (request, None), later
            ),
        ],
        quiet(contact + MARGIN, request - MARGIN, request + MARGIN, later),
    )


#: The labels the series of exim's exporter carry, as its scrape writes them.
EXIM_TARGET = {JOB_LABEL: exim.METRICS.job, 'instance': '10.0.0.1:9636'}


def _exim(group: Group) -> Iterator[Case]:
    """The relay's queue, holding a message through two retry intervals, and emptied once within them.

    A scrape fails in the middle of the first, which writes a staleness
    marker, and the queue holds the message on.
    """
    stuck = group.rule('MailQueueStuck')
    alert = stuck['alert']
    zero, held = dt.timedelta(0), _minutes(5)
    through = 2 * exim.RETRY_INTERVAL
    failed = held + exim.RETRY_INTERVAL
    until = held + 2 * through

    def queue(points: Mapping[dt.timedelta, Point]) -> list[Series]:
        return [series('exim_queue', EXIM_TARGET, {zero: 0, held: 2, **points}, until)]

    yield Case(
        f'{alert}: the queue never empties, and a scrape fails',
        queue({failed: STALE, failed + SCRAPE_INTERVAL: 2}),
        [
            Check(held + through - MARGIN, alert),
            Check(held + through + 2 * MARGIN, alert, [Alert(stuck, count=2)]),
            Check(until, alert, [Alert(stuck, count=2)]),
        ],
    )
    emptied = held + through - 2 * SCRAPE_INTERVAL
    yield Case(
        f'{alert}: the queue empties once within two retry intervals',
        queue({emptied: 0, emptied + SCRAPE_INTERVAL: 2}),
        [Check(held + through + 2 * MARGIN, alert), Check(emptied + through - MARGIN, alert)],
    )


#: The scheduled-job family's group, by the name the program declares it under.
SCHEDULED_JOBS_GROUP = 'scheduled-jobs'

WORKER_GUA_SYNC_TARGET = {JOB_LABEL: worker_gua_sync.JOB, 'instance': '192.168.70.10:9966'}


def worker_gua_sync_family(group: Group) -> Iterator[Case]:
    """Each `worker-gua-sync` readiness/reconcile gauge: silent at 1, silent before `for`, firing after `for`, resolved on recovery."""
    rules_by_metric = (
        (worker_gua_sync.LB_READY, group.rule('WorkerGuaSyncLbNotReady')),
        (worker_gua_sync.HOME_DENY_READY, group.rule('WorkerHomePrefixDenyDegraded')),
        (worker_gua_sync.RECONCILE_SUCCESS, group.rule('WorkerGuaSyncReconcileFailing')),
    )
    zero, drops = dt.timedelta(0), _minutes(2)
    for metric, rule in rules_by_metric:
        alert = rule['alert']
        pending = _pending(rule)
        recovers = drops + pending + _minutes(4)
        until = recovers + _minutes(4)
        yield Case(
            f'{alert}: silent while healthy, fires after pending at 0, resolves on return to 1',
            [series(metric, WORKER_GUA_SYNC_TARGET, {zero: 1, drops: 0, recovers: 1}, until)],
            [
                Check(drops - MARGIN, alert),
                Check(drops + pending - MARGIN, alert),
                Check(drops + pending + MARGIN, alert, [Alert(rule)]),
                Check(recovers - MARGIN, alert, [Alert(rule)]),
                Check(recovers + MARGIN, alert),
            ],
        )


#: The listener's container as kube-state-metrics labels it: the pod the
#: controller names after the set.
LISTENER = {
    'namespace': conventions.RUNNER_CONTROLLER_NAMESPACE,
    'pod': f'{runners.SCALE_SET}-5f7c9d-listener',
    'container': 'listener',
}


def runners_family(group: Group) -> Iterator[Case]:
    """The runners' listener, and the runners it has made."""
    yield from _listener(group)
    yield from _runners(group)


def _runner(
    name: str,
    phases: Mapping[dt.timedelta, str | None],
    until: dt.timedelta,
    *,
    gone: dt.timedelta | None = None,
    publisher: Labels = KSM,
) -> list[Series]:
    """kube-state-metrics' series for the runner `name`: one for each phase it comes to, from its time until the next's, and none past `gone`.

    `None` is a runner its controller has given no phase, whose series has no
    label for one.
    """
    labels = {
        'customresource_group': 'actions.github.com',
        'customresource_version': 'v1alpha1',
        KIND_LABEL: 'EphemeralRunner',
        'namespace': conventions.RUNNERS_NAMESPACE,
        'name': name,
    }
    ends = [*list(phases)[1:], gone]
    return [
        series(
            RUNNER_CREATED,
            {**publisher, **labels, **({RUNNER_PHASE_LABEL: phase} if phase is not None else {})},
            {start: timestamp(next(iter(phases))), **({end: STALE} if end is not None else {})},
            until,
        )
        for (start, phase), end in zip(phases.items(), ends, strict=True)
    ]


def _runners(group: Group) -> Iterator[Case]:
    """Runners that are refused, that fail again and again, that wait, and that work."""
    rule = group.rule(runners.NOT_STARTING.alert)
    alert, hold = rule['alert'], _pending(rule)
    start = _minutes(10)
    fires = start + hold + 2 * MARGIN
    firing = [Alert(rule)]

    deleted = fires + _minutes(20)
    until = deleted + _minutes(30)
    moves = start + hold / 2
    yield Case(
        'each runner is refused, and stands until it is deleted, while kube-state-metrics moves to another pod',
        [
            it
            for k in range(runners.MAX_RUNNERS)
            for it in (
                *_runner(f'refused-{k}', {start: 'Failed'}, until, gone=moves),
                *_runner(f'refused-{k}', {moves + RESTART: 'Failed'}, until, gone=deleted, publisher=MOVED),
            )
        ],
        [
            Check(start + hold - MARGIN, alert),
            Check(fires, alert, firing),
            Check(deleted - MARGIN, alert, firing),
            Check(deleted + SERIES_BRIDGE + 2 * MARGIN, alert),
        ],
    )

    # A runner's container ends as it starts, and the controller makes the
    # runner again every four minutes, until one gets its job.
    life, tries = _minutes(4), 12
    mended = start + life * tries
    until = mended + _minutes(40)
    yield Case(
        'a runner fails again and again under a new name, never `Failed`, until one runs',
        [
            it
            for k in range(tries)
            for born in (start + life * k,)
            for it in _runner(f'failing-{k}', {born: None, born + SCRAPE_INTERVAL: 'Pending'}, until, gone=born + life)
        ]
        + _runner('mended', {mended: 'Pending', mended + _minutes(1): 'Running'}, until),
        [
            Check(start + hold - MARGIN, alert),
            Check(fires, alert, firing),
            Check(mended - MARGIN, alert, firing),
            *(Check(mended + _minutes(minute), alert) for minute in range(3, 40)),
        ],
    )

    until = start + _minutes(60)
    yield Case(
        "a runner's pod waits for room, and has no phase",
        _runner('waiting', {start: None}, until),
        [Check(start + hold - MARGIN, alert), Check(fires, alert, firing)],
    )

    until = start + _minutes(120)
    yield Case(
        'every place is taken by a long job, and another job waits behind them',
        [
            it
            for k in range(runners.MAX_RUNNERS)
            for it in _runner(f'long-{k}', {start: 'Pending', start + _minutes(1): 'Running'}, until)
        ],
        [Check(start + _minutes(minute), alert) for minute in range(110)],
    )

    # A refused runner stands from the start; the others end after an hour.
    ended = start + _minutes(60)
    yield Case(
        'one runner is refused beside others at work, which end',
        [
            *_runner('refused', {start: 'Failed'}, until),
            *(
                it
                for k in range(runners.MAX_RUNNERS - 1)
                for it in _runner(f'at-work-{k}', {start: 'Running'}, until, gone=ended)
            ),
        ],
        [
            *(Check(start + _minutes(minute), alert) for minute in range(60)),
            Check(ended + SERIES_BRIDGE + hold + 2 * MARGIN, alert, firing),
        ],
    )

    jobs, apart = 30, _minutes(3)
    yield Case(
        'jobs of a minute come one after another, each on a runner that takes a minute to start',
        [
            it
            for k in range(jobs)
            for born in (start + apart * k,)
            for it in _runner(
                f'short-{k}', {born: 'Pending', born + _minutes(1): 'Running'}, until, gone=born + _minutes(2)
            )
        ],
        [Check(start + _minutes(minute), alert) for minute in range(110)],
    )


def _listener(group: Group) -> Iterator[Case]:
    """The runners' listener: away with no series, starting and ending again and again, away for less than the alert waits, and kube-state-metrics away."""
    rule = group.rule(runners.LISTENER_AWAY.alert)
    alert = rule['alert']
    running = 'kube_pod_container_status_running'
    start, bound = dt.timedelta(0), _minutes(15)

    def reported(until: dt.timedelta, points: Mapping[dt.timedelta, Point] | None = None) -> Series:
        return series('up', KSM, points or {start: 1}, until)

    def away(share: str) -> Alert:
        return Alert(rule, reading=f'最近 10 分钟里 {share} 的时间没有监听进程')

    gone, back = _minutes(20), _minutes(50)
    until = back + bound
    yield Case(
        'the listener goes, its series with it, and comes back',
        [reported(until), series(running, {**KSM, **LISTENER}, {start: 1, gone: STALE, back: 1}, until)],
        [
            Check(gone - MARGIN, alert),
            Check(gone + bound - 2 * MARGIN, alert),
            Check(gone + bound + 2 * MARGIN, alert, [away('100%')]),
            Check(back + bound - MARGIN, alert),
        ],
    )
    yield Case(
        'no listener has ever run',
        [reported(until)],
        [Check(until - MARGIN, alert, [away('100%')])],
    )
    # One reading in five finds it running, as GitHub refuses each in turn.
    steps = range(until // SCRAPE_INTERVAL + 1)
    refused: Mapping[dt.timedelta, Point] = {SCRAPE_INTERVAL * k: 1 if k % 5 == 0 else None for k in steps}
    yield Case(
        'each listener ends as it starts',
        [reported(until), series(running, {**KSM, **LISTENER}, refused, until)],
        [Check(until - MARGIN, alert, [away('80%')])],
    )
    restarted = gone + _minutes(8)
    yield Case(
        'the listener is away for a restart of its node',
        [reported(until), series(running, {**KSM, **LISTENER}, {start: 1, gone: STALE, restarted: 1}, until)],
        [Check(_minutes(minute), alert) for minute in range(1, until // _minutes(1))],
    )
    yield Case(
        'kube-state-metrics answers nothing',
        [
            reported(until, {start: 1, gone: 0}),
            series(running, {**KSM, **LISTENER}, {start: 1, gone: STALE}, until),
        ],
        [Check(_minutes(minute), alert) for minute in range(1, until // _minutes(1))],
    )


#: Each declared group's cases, by the group's name.
FAMILIES: Mapping[str, Family] = {
    'alert-channel': alert_channel,
    'nodes': nodes,
    'workloads': workloads,
    'portal': portal,
    'hath-readings': hath_readings,
    'backup-freshness': backup_freshness,
    BACKUP_SIZE_GROUP: backup_sizes_family,
    WORKER_GUA_SYNC_GROUP: worker_gua_sync_family,
    'volumes': volumes,
    'certificates': certificates,
    'metrics-store': metrics_store,
    'log-store': log_store,
    'homelab-host': host,
    SCHEDULED_JOBS_GROUP: scheduled_jobs,
    'scrape-targets': scrape_targets,
    'kubeconfig-copy': kubeconfig_copy,
    'etcd': etcd,
    'cpu': cpu,
    'memory': memory,
    'disk': disk,
    'network': network,
    'load-classes': load_classes,
    'apiserver': api_server,
    authelia.METRICS.job: scraped_family(_portal),
    authelia.GATE_RULES.name: _gate,
    hath.METRICS.job: scraped_family(_hath),
    exim.METRICS.job: scraped_family(_exim),
    runners.NAME: runners_family,
}


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='groups')
async def groups_fixture() -> dict[str, Group]:
    """Every rule group `k8s-base` declares and every group the `apps` program declares with an alert of its own, by name.

    `k8s-base` is configured with a copy of the kubeconfig whose certificate
    expires at `COPY_NOT_AFTER`, in place of the one `k8s_base_installation`
    configures; nothing else of the run differs. The scheduled-job family's
    group carries `MONTHLY`'s rules after the ones the program declares, as
    the program renders a row's. The `apps` program's groups are those that
    hold a rule whose expression names no `kube_cronjob_` series: a group of
    the scheduled-job family's two rules over one CronJob is the templates'
    that family's cases evaluate.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(k8s_base_installation, 'KUBECONFIG', kubeconfig(certificate_user(COPY_NOT_AFTER)))
        run: Run = await applied()
    apps = await apps_program.declared()
    declared_groups = [
        *(group for rule in run.monitor.of_type(VM_RULE) for group in rule.inputs['spec']['groups']),
        *(
            group
            for rule in apps.of_type(VM_RULE)
            for group in rule.inputs['spec']['groups']
            if any('kube_cronjob_' not in one['expr'] for one in group['rules'])
        ),
    ]
    groups: dict[str, Group] = {}
    for declared in declared_groups:
        assert declared['name'] not in groups, f'two groups are declared under the name {declared["name"]}'
        groups[declared['name']] = Group(declared['name'], declared['rules'])
    scheduled = groups[SCHEDULED_JOBS_GROUP]
    spec = rule_group_spec(RuleGroup(scheduled.name, scheduled_job_rules(MONTHLY)))
    groups[scheduled.name] = Group(scheduled.name, [*scheduled.rules, *cast('list[Rule]', spec['rules'])])
    return groups


def test_every_declared_group_has_cases(groups: dict[str, Group]) -> None:
    assert set(groups) == set(FAMILIES)


@pytest.mark.parametrize('name', FAMILIES)
def test_every_rule_of_the_group_fires_in_a_check_and_every_alert_is_silent_in_one(
    groups: dict[str, Group], name: str
) -> None:
    """Each declared alert, by identity, fires in some check; each alert name is silent in some check.

    The issue leg's check-in is the one exception to silence, since it fires
    always; the cluster's check-in fires only while the issue leg writes, so it
    is silent in some check like any other alert. Each record is read with a
    value in some case, and with none in another.
    """
    group = groups[name]
    cases = list(FAMILIES[name](group))
    checks = [check for case in cases for check in case.checks]
    fired = [alert.rule for check in checks for alert in check.firing]
    alerts = [rule for rule in group.rules if 'alert' in rule]
    unfired = [rule['alert'] for rule in alerts if not any(rule is one for one in fired)]
    assert not unfired, f'{name}: no check fires {unfired}'
    silent = {check.alert for check in checks if not check.firing}
    assert group.alerts - {ISSUE_LEG_CHECK_IN.alert} <= silent
    samples = [sample for case in cases for sample in case.samples]
    assert group.records <= {sample.record for sample in samples if sample.values}, f'{name}: a record is never read'
    assert group.records <= {sample.record for sample in samples if not sample.values}, (
        f'{name}: a record is never empty'
    )


@pytest.mark.timeout(CASE_TIMEOUT)
@pytest.mark.parametrize('name', FAMILIES)
def test_the_groups_alerts_are_what_each_case_says_they_are(
    groups: dict[str, Group], name: str, tmp_path: Path
) -> None:
    """One run of the tool over the family, each case a file of its own: a file has one set of rules and one interval.

    The tool stops at the first file that fails, and names the case in what it prints.
    """
    tool = pinned_tools.located(VMALERT_TOOL)
    group = groups[name]
    files: list[str] = []
    for index, case in enumerate(FAMILIES[name](group)):
        rules = _evaluated(case, group)
        written = tmp_path / f'rules-{index}.yaml'
        written.write_text(_yaml({'groups': [{'name': group.name, 'rules': rules}]}))
        test = tmp_path / f'case-{index}.yaml'
        test.write_text(
            _yaml(
                {
                    'rule_files': [written.name],
                    'evaluation_interval': conventions.duration(_step(case, rules)),
                    'tests': [_test(case, group.name)],
                }
            )
        )
        files.append(f'--files={test.name}')
    # Its storage is a temporary directory, made under the case's own.
    result = process_sessions.run(
        [tool, 'unittest', *files],
        timeout=COMMAND_TIMEOUT,
        cwd=tmp_path,
        env={**os.environ, 'TMPDIR': str(tmp_path)},
        text=True,
    )
    assert result.returncode == 0, f'{result.stdout}\n{result.stderr}'


def _yaml(data: object) -> str:
    # libyaml's emitter, which writes the longest cases in a fraction of the time.
    return yaml.dump(data, Dumper=yaml.CSafeDumper, sort_keys=False, width=1 << 20)


def test_vmalert_tool_is_the_release_of_the_vmalert_the_stack_chart_installs() -> None:
    """The cases run on the engine the cluster's vmalert runs: the `vmutils` pin is the stack chart's release.

    The cases encode that engine's reading of an expression -- the query
    step a bare selector is read over, `absent` after a staleness marker --
    so they hold for the cluster only while the two are one release. The
    release is the chart's declared `appVersion`, which `update_crds` records
    beside the bundle: a chart bump that moves it is red here once the record
    is rewritten on its branch, and a bump of the pin at once.
    """
    import tomllib

    pinned = tomllib.loads((ROOT / 'mise.toml').read_text())['tools'][VMUTILS]['version']
    path = sources.bundle_path(ROOT / 'Pulumi.yaml').parent / record.APP_VERSIONS_FILE_NAME
    recorded = json.loads(path.read_text())[f'versions:{CHART}-{STACK_CHART}']['appVersion']

    assert pinned == recorded.removeprefix('v')
