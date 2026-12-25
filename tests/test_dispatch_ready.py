"""The ready record as it is read back from its comment."""

from __future__ import annotations

from dataclasses import replace

import pytest

from kluster.scripts.dispatch import ready, record
from kluster.scripts.dispatch.forge import Comment
from kluster.scripts.dispatch.ready import Ready, Word
from kluster.scripts.dispatch.record import RecordUnreadable

ISSUE = 917
HEAD, START = 'a' * 40, 'b' * 40
QUOTED = Word('Merge it:\n\n```json\n{"pull": 1}\n```\n\nall of it.', frozenset({'preview (dns)', 'preview (apps)'}))


def _comment(found: Ready, *, mine: bool = True) -> Comment:
    return Comment(found.render(), mine=mine)


@pytest.mark.parametrize(
    'written',
    [
        Ready('session-a', 7, HEAD),
        Ready('session-a', 7, HEAD, start=START, on=6, remains='the drill,\nand its record', word=QUOTED),
        Ready('session-a', 7, HEAD, remains='the approval', word=Word('Go.', step='the worker is replaced')),
    ],
    ids=['least', 'most', 'step'],
)
@pytest.mark.parametrize('ending', ['', f'\n{record.ATTRIBUTION}'], ids=['bare', 'attributed'])
def test_a_ready_record_reads_back_as_it_was_written(written: Ready, ending: str) -> None:
    assert ready.parse(ISSUE, Comment(written.render() + ending, mine=True)) == written


def test_the_latest_ready_record_of_a_pull_request_counts() -> None:
    first, second, other = Ready('session-a', 7, HEAD), Ready('session-b', 7, START), Ready('session-a', 8, HEAD)
    forged = Ready('session-c', 7, 'c' * 40)
    comments = [_comment(first), _comment(second), _comment(other), _comment(forged, mine=False)]

    assert ready.latest(ISSUE, comments, 7) == second
    assert ready.latest(ISSUE, comments, 9) is None


def test_a_ready_record_that_does_not_read_hides_no_later_one_and_is_passed_over_by_none_before_it() -> None:
    """Nothing says whose it is, so what stood before it may be void."""
    unread, stands = Comment(f'{ready.HEADING}\n\nno block', mine=True), Ready('session-a', 7, HEAD)

    assert ready.latest(ISSUE, [unread, _comment(stands)], 7) == stands
    with pytest.raises(RecordUnreadable, match=f'#{ISSUE}'):
        _ = ready.latest(ISSUE, [_comment(stands), unread], 7)


@pytest.mark.parametrize('head', ['a' * 12, f'{HEAD}; echo', 'main'])
def test_a_head_that_is_no_full_commit_id_does_not_read(head: str) -> None:
    """A finding of the audit names it inside a command."""
    with pytest.raises(RecordUnreadable):
        _ = ready.parse(ISSUE, _comment(Ready('session-a', 7, head)))


def test_a_record_is_answered_by_what_left_its_own_pull_request_out_after_it() -> None:
    stands, again = _comment(Ready('session-a', 7, HEAD)), _comment(Ready('session-a', 7, START))
    out = Comment(ready.left_out(7, 'It conflicts.'), mine=True)
    others = Comment(ready.left_out(70, 'It conflicts.'), mine=True)
    forged = replace(out, mine=False)

    assert ready.answered(ISSUE, [stands, out, others], 7)
    assert not ready.answered(ISSUE, [stands, others, forged], 7)
    assert not ready.answered(ISSUE, [stands, out, again], 7)


def test_a_ready_record_is_no_dispatch_record() -> None:
    """A command that knows no ready record reads the issue's dispatches past one."""
    assert record.parse(ISSUE, _comment(Ready('session-a', 7, HEAD))) is None
