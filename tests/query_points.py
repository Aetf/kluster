"""How much memory vmsingle counts a query at before it reads a sample, which is what `-search.maxMemoryPerQuery` bounds.

`points` reads the points of each selector off the query, and `requested` is
the bytes the store counts those at. Both transcribe `evalRollupFuncNoCache`
and `evalRollupFuncWithSubquery` (`app/vmselect/promql/eval.go` at
VictoriaMetrics v1.150.0), and `tests/test_perf.py` holds them to what the
pinned store counts. `tests/test_monitoring.py` holds every declared rule to
the recent store's bound by them.
"""

from __future__ import annotations

import datetime as dt

import promql_parser

__all__ = ('points', 'requested')

#: The step vmalert asks each query with, which a subquery that names none
#: takes where no other holds it: its `-datasource.queryStep` default, which
#: the stack leaves unset.
QUERY_STEP = dt.timedelta(minutes=5)

#: What the store reads ahead of a subquery's range beside a step of it.
SUBQUERY_LEAD = dt.timedelta(minutes=5)

#: The bytes the store counts for a series a selector keeps, and for each of its points.
SERIES_BYTES = 1000
POINT_BYTES = 16


def points(expr: str) -> list[int]:
    """The most points a series each selector of a query at an instant is counted at, in the order the parser meets them.

    One where no subquery holds it, whatever range it reads over. Inside a
    subquery, one for each of its steps over its range, `SUBQUERY_LEAD` and a
    step on either side, both ends moved out to a whole step. A subquery
    inside another spans all of that besides its own, and takes the outer
    one's step where it names none. The store counts fewer where an end is on
    a step already: by one, and by more where that subquery holds another of
    a finer step.
    """
    found: list[int] = []
    # Of each subquery the walk is inside, its points, the time they span and its step; innermost last.
    inside = [(1, dt.timedelta(), QUERY_STEP)]

    def visit(node: promql_parser.Expr) -> bool:
        if isinstance(node, promql_parser.VectorSelector):
            found.append(inside[-1][0])
        elif isinstance(node, promql_parser.SubqueryExpr):
            assert node.range is not None, f'{expr!r}: a subquery over no range'
            _, span, outer_step = inside[-1]
            step = node.step or outer_step
            steps = -(-(span + node.range + SUBQUERY_LEAD + 2 * step) // step) + 1
            inside.append((steps + 1, steps * step, step))
        return True

    def leave(node: promql_parser.Expr) -> bool:
        if isinstance(node, promql_parser.SubqueryExpr):
            _ = inside.pop()
        return True

    _ = promql_parser.walk(promql_parser.parse(expr), pre_visit=visit, post_visit=leave)
    return found


def requested(points_of_a_series: int, series: int) -> int:
    """The bytes the store counts a selector at that keeps `series` series of `points_of_a_series` points each."""
    return series * (SERIES_BYTES + POINT_BYTES * points_of_a_series)
