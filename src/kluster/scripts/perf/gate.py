"""`perf gate`: a wave's window judged against every reading's budgets, beside the previous soak's.

migration.md §0 rule 6 is the rule; `kluster.lib.monitoring.readings` holds
every bound it reads and how each holds over a window, and this module copies
none of them.

**The window less its exclusions and its blind spells is a list of
stretches** (`Period`): the window with each cut out of it, overlapping ones
merged. An exclusion is a peak or a planned stop, load the cluster took on
purpose (`--exclude`). A blind spell is a spell of the home uplink down
(`--uplink-down`), in which the store holds nothing of the control plane
while the scraper runs at the home site, where vmagent runs today: the API
servers' `up` reads 0 and etcd's series go stale, whatever the control plane
did. A budget that holds `throughout` (`readings.Budget.throughout`) is read
through the exclusions and still leaves out the blind spells, which no line
reads; so is the baseline it is printed beside.

**A reading with no budget is printed as a diagnostic**, each of its series
beside the baseline's, deciding nothing; so is each series of a budgeted
reading that its budget does not bind, such as a platform container's
restarts beside the applications' (`readings.APPLICATIONS`).

**A bound is judged one of two ways**, by what it says of itself:

-   `Over.EVERY`, and a reading with no bound: the points of a range query
    of the reading at the scrape interval, from a window after each
    stretch's start, so each point's whole window lies inside one stretch
    and a window that straddles an exclusion's edge counts for neither
    side. The worst point is judged, or, for a budget that passes a glitch
    (`readings.Glitch`), its spells: on each member, the runs of points
    outside the limit a scrape interval apart, the member outside where any
    of its series is, in time order across the stretches. It breaches on a
    spell longer than the glitch's `lasting`, on a spell that starts less
    than its `apart` after the one before, and on a spell whose last point
    is the window's last, since nothing after the window reads whether it
    healed.
-   `Over.WHOLE`: the reading computed over each whole stretch at its end
    (`Reading.compute` at the stretch's length), summed. A counter's
    increase across a stretch spans a scrape gap that drops every one of
    the reading's own windows inside it.

**Absence is not a pass.** A bounded reading is expected on every control
plane (`conventions.CLOUD_NODES`) where its `per` holds `node`, and as at
least one series otherwise. A control plane with no point over part of a
stretch, but for a short gap read across (below), or no value for a stretch,
is unread there, and so is a reading with no node where none of its series
has one; an unread bound fails the gate as a breach does. A reading with no
node judges each of its series by its values alone, and a series only the
baseline holds decides nothing. A bound's series are those its `scope`
selects, matched here against each series' labels.

**A short gap in a budget's points is read across**: one of at most
`_SHORT_GAP` between two values, each inside the limit at every series of the
member present there, and never longer than the reading's own window. The
value after such a gap is read over a window that holds every sample the
scrape took inside it, so a counter loses nothing there, and what a gap can
hide is a gauge's dip no longer than the gap itself. A gap is the history's,
the same minute on every reading, so the rule is the gate's and no
reading's. A longer gap, one beside a value outside the limit, and one at a
stretch's start or end, with a value on one side only, stay unread.

**Each query goes to the history store** through the API server's service
proxy (`perf.cluster.history`), with `nocache=1`: the store's rollup cache
assumes samples arrive at the present, and OCI's pull and `perf import` both
write the past. A window is judged only once `readings.OCI_WINDOW` has passed
since it ended, the lag of the latest series to land. A query the store
refuses is refused in the store's own words, and nothing is judged.

**A range query is split into requests of at most `REQUEST_POINTS` points
of a series**, one after another at the same step, so a span of any length
stays inside the store's budget for one query. The budget is memory, which a
request costs in proportion to the series its selector finds times the
points it asks of each, and only the points are the gate's to set. The
series are the reading's own: a reading kept per pod finds every pod that ran
over the request's range, and summing them server-side would change what it
reads, where a shorter range holds fewer pods as well as fewer points.

The split keeps the values. The store computes a point from the samples its
window holds and the one before it, and fetches as far back for a request's
first point as for any other: the window, and five minutes more for a
function that reads the sample before its window, such as `rate` and
`increase` (`evalRollupFuncNoCache`, `app/vmselect/promql/eval.go`, and
`needSilenceIntervalForRollupFunc`, `app/vmselect/promql/rollup.go`, at
VictoriaMetrics v1.150.0). After its last point a request fetches nothing,
and the store carries the sample before an empty window into it only where
a sample follows (`rollupConfig.doInternal`, `rollup.go`), so each request
asks for `_SHORT_GAP`, rounded up to a whole step, past the last point it
keeps, and the next starts after that point. So a worst point stays the
worst, and a rate or an increase reads at a request's edge as it reads
inside one. What an edge can still move is a series' reading beside a
longer gap of its own that crosses the edge: where its points stop, by up
to `maxPrevInterval`, a step or two at the scrape interval
(`getMaxPrevInterval`), and what the store makes of a counter just after
the gap. Such a gap leaves a member with no other series there unread
across it either way. The store also estimates a series' scrape interval
for each request, from the last 20 intervals of the samples the request
fetched (`getScrapeInterval`), and takes `maxPrevInterval` and the window of
a bare selector from it; for a series scraped at a regular interval the
estimate is the same in every request, and one scraped irregularly over
most of those intervals before a request's end can read differently there.

A reading over a whole stretch (`Over.WHOLE`) is one instant query. The store costs it at one point for each series its
selectors find, except inside a subquery, which it evaluates at the
subquery's step across the whole stretch (`evalRollupFuncWithSubquery`,
`eval.go`). Today that is `containers_oom_killed`. The store narrows its
subquery to the containers last killed for their memory (`execBinaryOpArgs`,
`eval.go`), so it stays far inside the budget unsplit. A count over a
stretch stays one increase rather than a sum of pieces whose edges would
each read the counter afresh.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
import json
import logging
import math
import re
import urllib.parse
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

import promql_parser

from kluster import conventions, lib
from kluster.lib.monitoring.jobs import SCRAPE_INTERVAL
from kluster.lib.monitoring.readings import (
    CONTROL_PLANE,
    OCI_WINDOW,
    READINGS,
    Bound,
    Budget,
    Glitch,
    Over,
    Reading,
)
from kluster.scripts.perf.cluster import Answered, Api, history

__all__ = (
    'REQUEST_POINTS',
    'Arguments',
    'Interval',
    'Judged',
    'Line',
    'Period',
    'Refused',
    'Value',
    'Verdict',
    'instant',
    'interval',
    'judge',
)

log = logging.getLogger(__name__)

#: The node label every reading of a node groups by.
_NODE = 'node'

#: The longest gap between two of a budget's values inside its limit that is
#: read across rather than unread: a minute or two missing from the history.
_SHORT_GAP = dt.timedelta(minutes=2)

#: The most points of a series one request of a range query asks for. The
#: store refuses a request whose rollup needs more memory than it lends one
#: query: `1000 + 16 * points` bytes for each series the request's selector
#: finds (`evalRollupFuncNoCache`, `app/vmselect/promql/eval.go` at
#: VictoriaMetrics v1.150.0), against `-search.maxMemoryPerQuery` where that
#: is set, and in every case against a quarter of the memory the store allows
#: itself, shared by the queries under way. Six hours at the scrape interval
#: is about 12.5 kB a series, so a request holds thousands of series inside
#: the history store's limit (`monitoring.memory.HISTORY_STORE`).
REQUEST_POINTS = 720


class Refused(lib.Refused):
    """Arguments the gate judges nothing under."""


# -- Times -----------------------------------------------------------------------------


def instant(text: str) -> dt.datetime:
    """An RFC 3339 time with its zone, to the second."""
    try:
        at = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise Refused(f'{text!r} is not an RFC 3339 time') from exc
    if at.tzinfo is None:
        raise Refused(f'{text!r} names no zone')
    if at.microsecond:
        raise Refused(f'{text!r} is not a whole second')
    return at.astimezone(dt.UTC)


def _stamp(at: dt.datetime) -> str:
    return at.astimezone(dt.UTC).isoformat().replace('+00:00', 'Z')


@dataclass(frozen=True, order=True)
class Interval:
    """A stretch of time, its start before its end."""

    start: dt.datetime
    end: dt.datetime

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise Refused(f'{self} ends before it starts')

    def __str__(self) -> str:
        return f'{_stamp(self.start)}/{_stamp(self.end)}'

    @property
    def length(self) -> dt.timedelta:
        return self.end - self.start

    def overlaps(self, other: Interval) -> bool:
        return self.start < other.end and other.start < self.end


def interval(text: str) -> Interval:
    """Two RFC 3339 times joined by `/`, ISO 8601's form of an interval."""
    start, slash, end = text.partition('/')
    if not slash:
        raise Refused(f'{text!r} is not two times joined by `/`')
    return Interval(instant(start), instant(end))


@dataclass(frozen=True)
class Period:
    """A window the gate reads: the window, the peaks and planned stops it excludes, and the spells it could not see the cluster in."""

    window: Interval
    exclusions: tuple[Interval, ...] = ()
    blind: tuple[Interval, ...] = ()
    """The spells of the home uplink down, which every budget leaves out, a `throughout` one's included."""

    def stretches(self) -> tuple[Interval, ...]:
        """The window with every exclusion and every blind spell cut out of it."""
        kept: list[Interval] = []
        start = self.window.start
        for excluded in sorted((*self.exclusions, *self.blind)):
            if excluded.start > start:
                kept.append(Interval(start, min(excluded.start, self.window.end)))
            start = max(start, excluded.end)
            if start >= self.window.end:
                break
        if start < self.window.end:
            kept.append(Interval(start, self.window.end))
        return tuple(kept)


@dataclass(frozen=True)
class Arguments:
    """What a run of the gate is given: the wave's window, and the previous soak's."""

    window: Interval
    exclude: tuple[Interval, ...]
    baseline: Interval
    baseline_exclude: tuple[Interval, ...]
    uplink_down: tuple[Interval, ...] = ()
    """The window's spells of the home uplink down."""
    baseline_uplink_down: tuple[Interval, ...] = ()

    def periods(self) -> tuple[Period, Period]:
        """The window and the baseline, each with its exclusions and its spells of the uplink down."""
        return (
            Period(self.window, self.exclude, self.uplink_down),
            Period(self.baseline, self.baseline_exclude, self.baseline_uplink_down),
        )

    def __str__(self) -> str:
        """The run as its command line, which a wave's issue records and the next wave's baseline reads."""
        words = ['perf gate', f'--window {self.window}']
        words += [f'--exclude {excluded}' for excluded in self.exclude]
        words += [f'--uplink-down {spell}' for spell in self.uplink_down]
        words.append(f'--baseline {self.baseline}')
        words += [f'--baseline-exclude {excluded}' for excluded in self.baseline_exclude]
        words += [f'--baseline-uplink-down {spell}' for spell in self.baseline_uplink_down]
        return ' '.join(words)


def _refusals(arguments: Arguments, now: dt.datetime) -> Iterator[str]:
    landed = now - OCI_WINDOW
    for name, window, given in (
        ('window', arguments.window, (('--exclude', arguments.exclude), ('--uplink-down', arguments.uplink_down))),
        (
            'baseline',
            arguments.baseline,
            (
                ('--baseline-exclude', arguments.baseline_exclude),
                ('--baseline-uplink-down', arguments.baseline_uplink_down),
            ),
        ),
    ):
        if window.end > landed:
            yield (
                f'the {name} ends at {_stamp(window.end)}, less than {OCI_WINDOW} ago, so not every series of it '
                'has landed; run the gate after ' + _stamp(window.end + OCI_WINDOW)
            )
        yield from (
            f'the {flag} {interval} does not overlap the {name} {window}'
            for flag, intervals in given
            for interval in intervals
            if not interval.overlaps(window)
        )


# -- The store ---------------------------------------------------------------------------

#: A series' labels, sorted: what tells one series of a reading from another.
type Labels = tuple[tuple[str, str], ...]


def _labels(metric: Mapping[str, str]) -> Labels:
    return tuple(sorted(metric.items()))


def _ms(at: dt.datetime) -> int:
    return int(at.timestamp() * 1000)


def _seconds(at: dt.datetime) -> str:
    return str(int(at.timestamp()))


def _number(text: str) -> float | None:
    value = float(text)
    return None if math.isnan(value) else value


def _refusal(refused: Answered) -> Mapping[str, Any]:
    """The store's answer to a query it refused, which says why; the refusal itself where the answer is none of the store's."""
    try:
        answer = json.loads(refused.body)
    except ValueError:
        raise refused from None
    if not isinstance(answer, dict) or 'error' not in answer:
        raise refused
    return cast('Mapping[str, Any]', answer)


@dataclass(frozen=True)
class _Store:
    """The history store as the gate asks it, through `api`: a range query `per_request` points of a series at a time."""

    api: Api
    per_request: int

    def _result(self, path: str, query: Mapping[str, str]) -> list[Any]:
        try:
            answer = json.loads(self.api.get(history(f'{path}?{urllib.parse.urlencode({**query, "nocache": "1"})}')))
        except Answered as refused:
            answer = _refusal(refused)
        if answer.get('status') != 'success':
            raise lib.Refused(f'{path} answered {answer.get("errorType")}: {answer.get("error")}')
        return answer['data']['result']

    def points(
        self, reading: Reading, start: dt.datetime, end: dt.datetime, step: dt.timedelta, which: str
    ) -> dict[Labels, list[tuple[int, float]]]:
        """Each series of `reading` from `start` to `end` at `step`, its points as milliseconds and values, `NaN` left out.

        Asked in requests of `per_request` points at most, each logged before
        it is made. A request that does not reach `end` keeps its points up to
        its reach before its last: `_SHORT_GAP`, rounded up to a whole step,
        and at least one step. It asks for those only so that the store reads
        the ones it keeps with the samples after them, and the next request
        starts a step after the last point kept.
        """
        reach = step * max(1, math.ceil(_SHORT_GAP / step))
        if step * (self.per_request - 1) <= reach:
            raise ValueError(f'a request of {self.per_request} points keeps none before its reach of {reach}')
        found: dict[Labels, list[tuple[int, float]]] = {}
        at = start
        while at <= end:
            last = min(at + step * (self.per_request - 1), end)
            kept = _ms(end if last == end else last - reach)
            log.info(
                'reading %s every %s over %s/%s of the %s',
                reading.record,
                conventions.duration(step),
                _stamp(at),
                _stamp(last),
                which,
            )
            query = {
                'query': reading.history_query,
                'start': _seconds(at),
                'end': _seconds(last),
                'step': f'{int(step.total_seconds())}s',
            }
            for row in self._result('/api/v1/query_range', query):
                points = [
                    (ms, value)
                    for stamp, text in row['values']
                    if (ms := round(float(stamp) * 1000)) <= kept and (value := _number(text)) is not None
                ]
                if points:
                    found.setdefault(_labels(row['metric']), []).extend(points)
            at = _at(kept) + step
        return found

    def values(self, expr: str, at: dt.datetime) -> dict[Labels, float]:
        """Each series of `expr` at `at`, `NaN` left out."""
        found: dict[Labels, float] = {}
        for row in self._result('/api/v1/query', {'query': expr, 'time': _seconds(at)}):
            value = _number(row['value'][1])
            if value is not None:
                found[_labels(row['metric'])] = value
        return found


# -- Scope and members -----------------------------------------------------------------------


#: Whether a series is one a bound binds.
type Scope = Callable[[Labels], bool]

#: What a way of judging takes of one series' values over a period: a value, and when it was read.
type Taken = Callable[[Sequence[tuple[float, str]]], tuple[float, str]]


def _matches(scope: str) -> Scope:
    """Whether a series' labels are selected by `scope`, a matcher as a bound renders it in its alert."""
    selector = promql_parser.parse(f'scope{{{scope}}}')
    if not isinstance(selector, promql_parser.VectorSelector):
        raise ValueError(f'{scope!r} is not a matcher of labels')
    matchers = selector.matchers.matchers

    def one(labels: Mapping[str, str], name: str, op: promql_parser.MatchOp, value: str) -> bool:
        held = labels.get(name, '')
        if op == promql_parser.MatchOp.Equal:
            return held == value
        if op == promql_parser.MatchOp.NotEqual:
            return held != value
        found = re.fullmatch(value, held) is not None
        return found if op == promql_parser.MatchOp.Re else not found

    def matched(labels: Labels) -> bool:
        held = dict(labels)
        return all(one(held, matcher.name, matcher.op, matcher.value) for matcher in matchers)

    return matched


def _member(reading: Reading, labels: Labels) -> str:
    """The member a series of `reading` is read for: its node, or the series itself where the reading has no node."""
    if _NODE in reading.per:
        return f'{_NODE}="{dict(labels).get(_NODE, "")}"'
    return ','.join(f'{name}="{value}"' for name, value in labels if name in reading.per) or _WHOLE


#: What a reading with no node is read as a whole under: the member its
#: absence is judged on, and the member of a series that names none of its
#: `per`.
_WHOLE = '-'


def _covered(reading: Reading, labels: Labels) -> str:
    """What a series of `reading` counts toward the reading's presence on: its node, or the reading as a whole."""
    return _member(reading, labels) if _NODE in reading.per else _WHOLE


def _expected(reading: Reading) -> tuple[str, ...]:
    """Where a bounded reading must have a value: every control plane where it has a node, and otherwise anywhere."""
    if _NODE in reading.per:
        return tuple(f'{_NODE}="{node}"' for node in conventions.CLOUD_NODES)
    return (_WHOLE,)


# -- Judging ----------------------------------------------------------------------------------


class Verdict(StrEnum):
    """What a bound came to on a member."""

    HELD = 'held'
    BREACHED = 'BREACHED'
    UNREAD = 'UNREAD'


@dataclass(frozen=True)
class Value:
    """A reading's value on one member over a period: the series it was worst on, when, and where it had none."""

    value: float | None
    series: Labels = ()
    when: str = ''
    unread: tuple[Interval, ...] = ()
    mean: float | None = None
    """For a reading with no bound: the mean of its points beside their maximum."""
    spells: tuple[Interval, ...] = ()
    """For a budget that passes a glitch: each run of the member's points outside the limit."""
    broken: Interval | None = None
    """The first of `spells` the glitch does not pass: too long, too soon after the one before, or open at the end."""

    def __str__(self) -> str:
        if self.value is None:
            return 'none'
        shown = f'{self.value:.6g}'
        if self.mean is not None:
            shown = f'mean {self.mean:.6g}, max {shown}'
        shown = f'{shown} at {self.when}' if self.when else shown
        return f'{shown} in spells {", ".join(map(str, self.spells))}' if self.spells else shown


@dataclass(frozen=True)
class Line:
    """One bound, or one unbounded reading, on one member: the window's value and the baseline's."""

    record: str
    member: str
    statistic: str
    value: Value
    baseline: Value
    bound: Budget | None = None
    judged: bool = True
    """Whether the window holds the member: one that only the baseline holds decides nothing."""

    @property
    def verdict(self) -> Verdict | None:
        """Whether the bound held over the window; `None` for a reading with no bound or a member of the baseline alone."""
        if self.bound is None or not self.judged:
            return None
        if self.value.unread or self.value.value is None:
            return Verdict.UNREAD
        if self.bound.glitch is not None:
            return Verdict.HELD if self.value.broken is None else Verdict.BREACHED
        return Verdict.BREACHED if _outside(self.bound, self.value.value) else Verdict.HELD

    def __str__(self) -> str:
        words = [self.record, self.member, self.statistic, str(self.value), f'baseline {_unread(self.baseline)}']
        if self.bound is not None:
            side = 'at most' if self.bound.bound is Bound.AT_MOST else 'at least'
            words.append(f'{side} {self.bound.limit:g} ("{self.bound.stated}")')
            verdict = self.verdict
            if verdict is None:
                words.append('in the baseline alone')
            elif verdict is Verdict.UNREAD:
                words.append(f'UNREAD {_gaps(self.value)}')
            elif verdict is Verdict.BREACHED:
                at = self.value.broken or self.value.when
                words.append(f'BREACHED at {at}' if at else 'BREACHED')
            else:
                words.append(str(verdict))
        return '  '.join(words)


def _gaps(value: Value) -> str:
    return ', '.join(str(gap) for gap in value.unread) or 'everywhere'


def _unread(value: Value) -> str:
    return f'{value} (unread {_gaps(value)})' if value.unread or value.value is None else str(value)


def _outside(bound: Budget, value: float) -> bool:
    return value > bound.limit if bound.bound is Bound.AT_MOST else value < bound.limit


def _worse(bound: Bound) -> Callable[[float, float], bool]:
    return (lambda a, b: a > b) if bound is Bound.AT_MOST else (lambda a, b: a < b)


@dataclass(frozen=True)
class _Read:
    """What one way of judging read of a reading over a period: each series' values, and each member's gaps."""

    values: dict[Labels, list[tuple[float, str]]] = field(default_factory=dict[Labels, list[tuple[float, str]]])
    """Each series' values, with when each was read."""
    unread: dict[str, list[Interval]] = field(default_factory=dict[str, list[Interval]])
    """Where each member had no value."""
    points: dict[Labels, list[tuple[int, float]]] = field(default_factory=dict[Labels, list[tuple[int, float]]])
    """Each series' points, as milliseconds and values, where they were read at a step."""


def _ms_of(span: dt.timedelta) -> int:
    return int(span.total_seconds() * 1000)


def _at(ms: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC)


#: Whether a gap between two of a member's points, each in milliseconds, is read across.
type Across = Callable[[int, int], bool]


def _gaps_in(
    stamps: Sequence[int], start: dt.datetime, end: dt.datetime, step: dt.timedelta, across: Across | None = None
) -> list[Interval]:
    """Where a member's points, every `step` from `start` to `end`, are missing, but for a gap read `across`."""
    held = set(stamps)
    edges = [_ms(start), *sorted(held), _ms(end)]
    return [
        Interval(_at(a), _at(b))
        for a, b in itertools.pairwise(edges)
        if b - a > _ms_of(step) and not (across is not None and a in held and b in held and across(a, b))
    ]


def _short(reading: Reading, inside: Callable[[float], bool], values: Mapping[int, Sequence[float]]) -> Across:
    """A gap no longer than `_SHORT_GAP` or the reading's window, between two points where every value is `inside`."""
    longest = _ms_of(min(_SHORT_GAP, reading.window))
    return lambda a, b: b - a <= longest and all(inside(value) for at in (a, b) for value in values[at])


def _every(
    store: _Store,
    reading: Reading,
    spans: Sequence[Interval],
    step: dt.timedelta,
    which: str,
    scope: Scope,
    inside: Callable[[float], bool] | None = None,
) -> _Read:
    """The reading's points over each span at `step`, each counted where its whole window lies inside the span.

    Where `inside` is given, a short gap between two points at which every
    value is inside is read across rather than unread (`_short`).
    """
    read = _Read()
    window = reading.window
    for span in spans:
        # The first point whose whole window lies inside the span. The store
        # answers from the start it is asked for: it aligns a range query's
        # start down to its step only where it may cache the answer, which
        # `nocache=1` turns off (`queryRangeHandler`,
        # `app/vmselect/prometheus/prometheus.go` at VictoriaMetrics v1.150.0).
        start = span.start + window
        if start > span.end:
            continue
        stamps: dict[str, dict[int, list[float]]] = {}
        for labels, series in store.points(reading, start, span.end, step, which).items():
            if not scope(labels):
                continue
            read.values.setdefault(labels, []).extend((value, _stamp(_at(at))) for at, value in series)
            read.points.setdefault(labels, []).extend(series)
            held = stamps.setdefault(_covered(reading, labels), {})
            for at, value in series:
                held.setdefault(at, []).append(value)
        for member in {*stamps, *_expected(reading), *read.unread}:
            values = stamps.get(member, {})
            across = None if inside is None else _short(reading, inside, values)
            read.unread.setdefault(member, []).extend(_gaps_in(list(values), start, span.end, step, across))
    return read


def _whole(store: _Store, reading: Reading, spans: Sequence[Interval], which: str, scope: Scope) -> _Read:
    """The reading computed over each whole span, at its end."""
    read = _Read()
    for span in spans:
        log.info('reading %s over the whole of %s of the %s', reading.record, span, which)
        seen: set[str] = set()
        for labels, value in store.values(reading.compute(span.length), span.end).items():
            if not scope(labels):
                continue
            read.values.setdefault(labels, []).append((value, str(span)))
            seen.add(_covered(reading, labels))
        for member in {*seen, *_expected(reading), *read.unread}:
            read.unread.setdefault(member, []).extend([] if member in seen else [span])
    return read


def _judged(reading: Reading, read: _Read, bound: Bound, taken: Taken) -> dict[str, Value]:
    """Each member's value: the worst of its series, by what `taken` makes of each series' values.

    Where it has none is unread on the member it counts toward: a control
    plane, or, for a reading with no node, the reading as a whole, whose
    every series is judged on its own values and none on its own gaps. So a
    control plane, or a reading with no node, that the store holds nothing
    of is unread rather than left out.
    """
    worse = _worse(bound)
    members: dict[str, Value] = {}
    for labels, values in read.values.items():
        value, when = taken(values)
        member = _member(reading, labels)
        held = members.get(member)
        if held is None or held.value is None or worse(value, held.value):
            members[member] = Value(value, labels, when)
    for member in _expected(reading):
        gaps = tuple(read.unread.get(member, ()))
        held = members.get(member)
        if held is not None:
            members[member] = dataclasses.replace(held, unread=gaps)
        elif gaps or _NODE in reading.per or not members:
            members[member] = Value(None, unread=gaps)
    return members


def _worst(bound: Bound) -> Taken:
    worse = _worse(bound)

    def taken(values: Sequence[tuple[float, str]]) -> tuple[float, str]:
        found = values[0]
        for value in values[1:]:
            if worse(value[0], found[0]):
                found = value
        return found

    return taken


def _sum(values: Sequence[tuple[float, str]]) -> tuple[float, str]:
    largest = max(values)
    return sum(value for value, _ in values), largest[1] if largest[0] else ''


def _spells(points: Iterable[tuple[int, float]], outside: Callable[[float], bool]) -> tuple[Interval, ...]:
    """The runs of points outside a scrape interval apart, each from its first point to its last plus an interval."""
    step = _ms_of(SCRAPE_INTERVAL)
    runs: list[list[int]] = []
    for at in sorted({at for at, value in points if outside(value)}):
        if runs and at - runs[-1][1] <= step:
            runs[-1][1] = at
        else:
            runs.append([at, at])
    return tuple(Interval(_at(first), _at(last + step)) for first, last in runs)


def _broken(glitch: Glitch, spells: Sequence[Interval], end: dt.datetime) -> Interval | None:
    """The first spell `glitch` does not pass: longer than it lasts, too soon after the one before, or open at `end`."""
    for previous, spell in zip((None, *spells), spells, strict=False):
        if (
            spell.length > glitch.lasting
            or (previous is not None and spell.start - previous.start < glitch.apart)
            or spell.end > end
        ):
            return spell
    return None


def _glitched(
    reading: Reading, read: _Read, budget: Budget, glitch: Glitch, end: dt.datetime, members: Mapping[str, Value]
) -> dict[str, Value]:
    """Each member's value with its spells, its series' together, and the one that breaks `glitch` before `end`."""
    points: dict[str, list[tuple[int, float]]] = {}
    for labels, series in read.points.items():
        points.setdefault(_member(reading, labels), []).extend(series)
    spelled: dict[str, Value] = {}
    for member, value in members.items():
        spells = _spells(points.get(member, ()), lambda held: _outside(budget, held))
        spelled[member] = dataclasses.replace(value, spells=spells, broken=_broken(glitch, spells, end))
    return spelled


def _budget(store: _Store, reading: Reading, budget: Budget, period: Period, which: str) -> dict[str, Value]:
    spans = period.stretches()
    scope = _matches(budget.scope)
    if budget.over is Over.WHOLE:
        return _judged(reading, _whole(store, reading, spans, which, scope), budget.bound, _sum)
    read = _every(
        store, reading, spans, SCRAPE_INTERVAL, which, scope, inside=lambda value: not _outside(budget, value)
    )
    members = _judged(reading, read, budget.bound, _worst(budget.bound))
    if budget.glitch is None:
        return members
    return _glitched(reading, read, budget, budget.glitch, period.window.end, members)


def _diagnosed(reading: Reading) -> str:
    """The series a diagnostic is printed for, as a matcher: the control planes' of a reading of a node, and otherwise every one."""
    return CONTROL_PLANE if _NODE in reading.per else ''


def _unbounded(
    store: _Store, reading: Reading, period: Period, which: str, *, unless: str | None = None
) -> dict[str, Value]:
    """Each series' mean and maximum over the period, of the series of `_diagnosed` that `unless`, a budget's scope, does not select."""
    diagnosed = _matches(_diagnosed(reading))
    bound = _matches(unless) if unless is not None else None

    def scope(labels: Labels) -> bool:
        return diagnosed(labels) and not (bound is not None and bound(labels))

    read = _every(store, reading, period.stretches(), SCRAPE_INTERVAL, which, scope)
    found: dict[str, Value] = {}
    for labels, values in read.values.items():
        value, when = max(values)
        series = ','.join(f'{name}="{held}"' for name, held in labels if name in reading.per) or '-'
        found[series] = Value(value, labels, when, mean=sum(held for held, _ in values) / len(values))
    return found


@dataclass(frozen=True)
class Judged:
    """A run of the gate: its arguments, and a line per bound and per unbounded reading on each member."""

    arguments: Arguments
    lines: tuple[Line, ...]

    @property
    def failed(self) -> tuple[Line, ...]:
        """The lines that stop the next wave: each bound breached or unread on a member."""
        return tuple(line for line in self.lines if line.verdict in (Verdict.BREACHED, Verdict.UNREAD))


def _lines(
    reading: Reading,
    statistic: str,
    bound: Budget | None,
    window: Mapping[str, Value],
    baseline: Mapping[str, Value],
) -> Iterator[Line]:
    for member in sorted({*window, *baseline}):
        yield Line(
            reading.record,
            member,
            statistic,
            window.get(member, Value(None)),
            baseline.get(member, Value(None)),
            bound,
            judged=member in window,
        )


_STATISTICS: Mapping[Over, str] = {
    Over.EVERY: 'worst',
    Over.WHOLE: 'whole',
}


def _over(budget: Budget, period: Period) -> Period:
    """The period `budget` is judged over: the window less its blind spells alone where it holds throughout, and less its exclusions too otherwise."""
    return Period(period.window, blind=period.blind) if budget.throughout else period


def _statistic(budget: Budget) -> str:
    """How a budget's line is taken: its `Over`, and `throughout` where its peaks and planned stops are read too."""
    taken = _STATISTICS[budget.over]
    return f'{taken} throughout' if budget.throughout else taken


def judge(
    arguments: Arguments,
    api: Api,
    *,
    now: dt.datetime,
    readings: Sequence[Reading] = READINGS,
    per_request: int = REQUEST_POINTS,
) -> Judged:
    """Every reading over the window and the baseline, each bound judged on every member; `Refused` before any query.

    A range query asks the store for `per_request` points of a series at most at a time.
    """
    refusals = list(_refusals(arguments, now))
    if refusals:
        raise Refused('; '.join(refusals))
    store = _Store(api, per_request)
    periods = arguments.periods()
    lines: list[Line] = []
    for reading in readings:
        budget = reading.budget
        if budget is not None:
            window, baseline = (_over(budget, period) for period in periods)
            read = (
                _budget(store, reading, budget, window, 'window'),
                _budget(store, reading, budget, baseline, 'baseline'),
            )
            lines.extend(_lines(reading, _statistic(budget), budget, *read))
            if budget.scope != _diagnosed(reading):
                read = (
                    _unbounded(store, reading, window, 'window', unless=budget.scope),
                    _unbounded(store, reading, baseline, 'baseline', unless=budget.scope),
                )
                lines.extend(_lines(reading, 'points', None, *read))
        else:
            window, baseline = periods
            read = _unbounded(store, reading, window, 'window'), _unbounded(store, reading, baseline, 'baseline')
            lines.extend(_lines(reading, 'points', None, *read))
    return Judged(arguments, tuple(lines))
