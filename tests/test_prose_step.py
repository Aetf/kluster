"""The prose gate retries a file the checker was killed on, once.

`prose` runs `ltex-cli-plus` one markdown file at a time under a per-file
`timeout`, and tells that bound's exit 124 from the checker's own verdicts
(framework/ci.md §3). A 124 on a file is retried once, on that file alone. A
retry that passes prints its own duration as a notice, a second 124 fails the
run naming the file, and any other exit is a verdict and not retried. Each
annotation is held whole, since a search over annotations is how a recurrence
is found.

The checker is a stand-in that answers each file from a script of exit codes,
one per invocation, and logs every invocation, so a case reads how many times
a file was checked and what the run printed.
"""

from __future__ import annotations

import re

import pytest

from kluster.scripts import prose


def run(script: dict[str, list[int]], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, list[str]]:
    """Check one file per key of `script`; the exit, what was printed, and the files checked, in order."""
    checked: list[str] = []

    def check(file: str) -> int:
        checked.append(file)
        return script[file].pop(0)

    code = prose.check_each(list(script), check)
    return code, capsys.readouterr().out, checked


def test_a_file_killed_once_is_retried_and_its_pass_is_the_verdict(capsys: pytest.CaptureFixture[str]) -> None:
    code, output, checked = run({'a.md': [124, 0], 'b.md': [0]}, capsys)

    assert code == 0, output
    assert checked == ['a.md', 'a.md', 'b.md']
    # Whole lines: the file, the elapsed seconds and the bound are what a
    # search over annotations finds a recurrence by. The numbers are matched
    # as numbers, since the elapsed time is wall-clock seconds.
    assert re.search(
        r'^::warning file=a\.md::ltex-cli-plus timed out on a\.md after \d+s \(bound \d+s\); retrying it once$',
        output,
        re.M,
    ), output
    assert re.search(r'^::notice file=a\.md::ltex-cli-plus passed a\.md on retry after \d+s$', output, re.M), output


def test_a_file_killed_twice_fails_the_run_naming_it(capsys: pytest.CaptureFixture[str]) -> None:
    code, output, checked = run({'a.md': [124, 124, 124], 'b.md': [0]}, capsys)

    assert code == 124, output
    # One retry, not a loop: the third code in the script is never read.
    assert checked == ['a.md', 'a.md', 'b.md']
    assert re.search(
        r'^::error file=a\.md::ltex-cli-plus timed out on a\.md again after \d+s \(bound \d+s\)$', output, re.M
    ), output
    assert '::notice' not in output


def test_a_verdict_on_the_retry_is_the_verdict(capsys: pytest.CaptureFixture[str]) -> None:
    code, output, checked = run({'a.md': [124, 3], 'b.md': [0]}, capsys)

    assert code == 3, output
    assert checked == ['a.md', 'a.md', 'b.md']
    assert '::notice' not in output
    assert '::error' not in output


def test_a_verdict_is_not_retried(capsys: pytest.CaptureFixture[str]) -> None:
    code, output, checked = run({'a.md': [1, 0], 'b.md': [0]}, capsys)

    assert code == 1, output
    assert checked == ['a.md', 'b.md']
    assert '::warning' not in output
    assert '::notice' not in output


def test_every_file_passing_passes_with_no_retry(capsys: pytest.CaptureFixture[str]) -> None:
    code, output, checked = run({'a.md': [0], 'b.md': [0]}, capsys)

    assert code == 0, output
    assert checked == ['a.md', 'b.md']
    assert '::warning' not in output
    assert '::notice' not in output
