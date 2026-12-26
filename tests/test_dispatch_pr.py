"""`dispatch pr`: opening and editing pull requests over REST, and the CLI entry point.

Each case exercises `open_pull`, `edit_pull`, `cli.main`, or `hooks.builder_refusals`
against `memory_forge`'s forge, asserting both refusal before any forge write
and the resulting pull request state when validation passes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from memory_forge import BODY, MemoryForge

from kluster.lib import Refused
from kluster.scripts.dispatch import brief, claim, cli, hooks, ledger, pr, prcheck, record
from kluster.scripts.dispatch.forge import CODE, LEDGER, MAIN, PullRequest
from kluster.scripts.dispatch.paths import OwnedPath

SESSION = 'session-a'
LABELS = ('area/ops', 'kind/task')
ISSUE = 910
OTHER = 911
PULL = 4910
BRANCH = 'b-910-work'
WORKSPACE = 'b-910'
RFC = 'rfc-010 slice 4'


def _claim(on: MemoryForge, issue: int, role: str = 'builder', **front: object) -> None:
    fields: dict[str, object] = {
        'issue': issue,
        'role': role,
        'done': 'It lands.',
        'owned': ['src/x.py'],
        'closes': True,
        'workspace': f'b-{issue}',
        'branch': BRANCH,
        **front,
    }
    text = ''.join(f'{name}: {json.dumps(value)}\n' for name, value in fields.items())
    dispatched = claim.Dispatch(brief.read(f'---\n{text}---\n'.encode()), SESSION)
    _ = claim.claim(on, dispatched, issue, frozenset(), now=on.clock.now)


def _record_without_closes(on: MemoryForge, issue: int = ISSUE, branch: str = BRANCH) -> None:
    front = brief.FrontMatter(
        issue=issue,
        role=brief.Role.BUILDER,
        done='It lands.',
        owned=(OwnedPath.parse('src/x.py'),),
        closes=None,
        rfc=None,
        workspace=WORKSPACE,
        branch=branch,
        pr=None,
    )
    on.comment(issue, record.Record(event=record.Event.CLAIM, session=SESSION, front=front, start=True).render())
    on.relabel(issue, add=[ledger.CLAIMED])


def _valid_body(issue: int = ISSUE, *, closes: bool = True) -> str:
    keyword = 'Closes' if closes else 'Refs'
    return BODY.format(line=f'{keyword} {LEDGER}#{issue}')


def _forbid_writes(on: MemoryForge) -> None:
    def fail(what: str) -> None:
        raise AssertionError(f'unexpected forge write: {what}')

    on.after_write = fail


@pytest.fixture
def on() -> MemoryForge:
    made = MemoryForge()
    made.add(ISSUE, *LABELS, title='a task')
    made.add(OTHER, *LABELS, title='another task')
    return made


# -- open_pull ----------------------------------------------------------------


@pytest.mark.parametrize('head', ['', '   ', MAIN, f'Aetf:{BRANCH}'], ids=['empty', 'blank', 'main', 'owner-qualified'])
def test_open_pull_refuses_bad_branch_before_touching_the_forge(
    monkeypatch: pytest.MonkeyPatch, on: MemoryForge, head: str
) -> None:
    def untouched(**_: object) -> object:
        raise AssertionError('forge should not be read for an invalid branch name')

    monkeypatch.setattr(on, 'issues', untouched)
    with pytest.raises(Refused):
        _ = pr.open_pull(on, head=head, title='work', body=_valid_body())


def test_open_pull_refuses_when_no_live_dispatch_names_the_branch(on: MemoryForge) -> None:
    on.relabel(OTHER, add=[ledger.CLAIMED])
    on.comment(OTHER, f'{record.HEADING}\n\nNot a json block.')
    _forbid_writes(on)

    with pytest.raises(Refused) as exc_info:
        _ = pr.open_pull(on, head=BRANCH, title='work', body=_valid_body())

    message = str(exc_info.value)
    assert BRANCH in message
    assert f'#{OTHER}' in message


def test_open_pull_refuses_when_multiple_issues_name_the_branch(on: MemoryForge) -> None:
    _claim(on, ISSUE, workspace='b-910', branch=BRANCH)
    _claim(on, OTHER, workspace='b-911', branch=BRANCH)
    _forbid_writes(on)

    with pytest.raises(Refused) as exc_info:
        _ = pr.open_pull(on, head=BRANCH, title='work', body=_valid_body())

    message = str(exc_info.value)
    assert f'#{ISSUE}' in message
    assert f'#{OTHER}' in message


def test_open_pull_refuses_design_beside_another_opening_dispatch_on_the_branch(on: MemoryForge) -> None:
    _claim(on, ISSUE, role='builder', workspace='b-910', branch=BRANCH)
    _claim(on, ISSUE, role='design', workspace='d-910', branch=BRANCH)
    _forbid_writes(on)

    with pytest.raises(Refused) as exc_info:
        _ = pr.open_pull(on, head=BRANCH, title='work', body=_valid_body())

    message = str(exc_info.value)
    assert 'b-910' in message
    assert 'd-910' in message


def test_open_pull_uses_latest_live_builder_dispatch_on_the_same_issue(on: MemoryForge) -> None:
    _claim(on, ISSUE, workspace='b-910-first', branch=BRANCH, closes=False)
    _claim(on, ISSUE, workspace='b-910-second', branch=BRANCH, closes=True)

    url = pr.open_pull(on, head=BRANCH, title='work', body=_valid_body(ISSUE, closes=True))

    assert url == f'https://github.com/{CODE}/pull/1'
    assert on.requests[1].into == MAIN
    assert on.requests[1].branch == BRANCH


def test_open_pull_refuses_record_missing_closes(on: MemoryForge) -> None:
    _record_without_closes(on)
    _forbid_writes(on)

    # A `Refs` body would pass `prbody.lint` if `closes=None` were treated as falsy.
    with pytest.raises(Refused) as exc_info:
        _ = pr.open_pull(on, head=BRANCH, title='work', body=_valid_body(ISSUE, closes=False))

    message = str(exc_info.value)
    assert f'#{ISSUE}' in message
    assert BRANCH in message


def test_open_pull_refuses_blank_title_bad_rfc_prefix_and_bad_body_before_writing(on: MemoryForge) -> None:
    on.add(ISSUE, *LABELS, title=f'{RFC}: the work')
    _claim(on, ISSUE, rfc=RFC)
    _forbid_writes(on)

    with pytest.raises(Refused, match='blank'):
        _ = pr.open_pull(on, head=BRANCH, title='   ', body=_valid_body())

    with pytest.raises(Refused) as both:
        _ = pr.open_pull(on, head=BRANCH, title='wrong title', body='missing everything')
    assert f'{RFC}:' in str(both.value)
    assert '## Live' in str(both.value)


def test_open_pull_opens_against_main_when_valid(on: MemoryForge) -> None:
    on.add(ISSUE, *LABELS, title=f'{RFC}: the work')
    _claim(on, ISSUE, rfc=RFC)
    body = _valid_body()

    url = pr.open_pull(on, head=BRANCH, title=f'{RFC}: open it', body=body)

    assert url == f'https://github.com/{CODE}/pull/1'
    created = on.requests[1]
    assert (created.state, created.into, created.branch, created.title, created.body) == (
        'OPEN',
        MAIN,
        BRANCH,
        f'{RFC}: open it',
        body,
    )


# -- edit_pull ----------------------------------------------------------------


def test_edit_pull_refuses_empty_edit_before_touching_the_forge(
    monkeypatch: pytest.MonkeyPatch, on: MemoryForge
) -> None:
    def untouched(_number: int) -> object:
        raise AssertionError('forge should not be read when neither title nor body is provided')

    monkeypatch.setattr(on, 'pull_request', untouched)
    with pytest.raises(Refused):
        _ = pr.edit_pull(on, PULL)


@pytest.mark.parametrize('state', ['CLOSED', 'MERGED'])
def test_edit_pull_refuses_non_open_pull_request(on: MemoryForge, state: str) -> None:
    _claim(on, ISSUE)
    on.requests[PULL] = PullRequest(PULL, 'work', _valid_body(), state, BRANCH, 'a' * 40, 'b' * 40, ())
    _forbid_writes(on)

    with pytest.raises(Refused, match=state):
        _ = pr.edit_pull(on, PULL, title='updated')


def test_edit_pull_refuses_missing_or_ambiguous_dispatch(on: MemoryForge) -> None:
    on.requests[PULL] = PullRequest(PULL, 'work', _valid_body(), 'OPEN', BRANCH, 'a' * 40, 'b' * 40, ())
    _forbid_writes(on)

    with pytest.raises(prcheck.NotOpened):
        _ = pr.edit_pull(on, PULL, title='updated')

    on.after_write = None
    _claim(on, ISSUE, workspace='b-910', branch=BRANCH)
    _claim(on, OTHER, workspace='b-911', branch=BRANCH)
    _forbid_writes(on)

    with pytest.raises(prcheck.PullUnreadable):
        _ = pr.edit_pull(on, PULL, title='updated')


def test_edit_pull_refuses_invalid_title_body_or_missing_closes_before_writing(on: MemoryForge) -> None:
    on.add(ISSUE, *LABELS, title=f'{RFC}: the work')
    _claim(on, ISSUE, rfc=RFC)
    on.requests[PULL] = PullRequest(PULL, f'{RFC}: old', _valid_body(), 'OPEN', BRANCH, 'a' * 40, 'b' * 40, ())
    _forbid_writes(on)

    with pytest.raises(Refused, match='blank'):
        _ = pr.edit_pull(on, PULL, title='  ')

    with pytest.raises(Refused) as both:
        _ = pr.edit_pull(on, PULL, title='no prefix', body='not in form')
    assert f'{RFC}:' in str(both.value)
    assert '## Live' in str(both.value)

    no_closes = MemoryForge()
    no_closes.add(ISSUE, *LABELS)
    _record_without_closes(no_closes)
    no_closes.requests[PULL] = PullRequest(PULL, 'work', _valid_body(), 'OPEN', BRANCH, 'a' * 40, 'b' * 40, ())
    _forbid_writes(no_closes)

    # A `Refs` body would pass `prbody.lint` if `closes=None` were treated as falsy.
    with pytest.raises(Refused, match=f'#{ISSUE}'):
        _ = pr.edit_pull(no_closes, PULL, body=_valid_body(ISSUE, closes=False))


def test_edit_pull_updates_branch_matched_builder_and_pr_matched_design_pull_requests(on: MemoryForge) -> None:
    _claim(on, ISSUE, closes=True)
    on.requests[PULL] = PullRequest(PULL, 'old title', 'broken', 'OPEN', BRANCH, 'a' * 40, 'b' * 40, ())
    new_body = _valid_body(ISSUE, closes=True)

    url = pr.edit_pull(on, PULL, title='new title', body=new_body)

    assert url == f'https://github.com/{CODE}/pull/{PULL}'
    assert on.requests[PULL].title == 'new title'
    assert on.requests[PULL].body == new_body

    # A design dispatch that names the PR number rather than the branch.
    design_pull = PULL + 1
    _claim(on, OTHER, role='design', workspace='d-911', branch=None, pr=design_pull, closes=False)
    on.requests[design_pull] = PullRequest(
        design_pull, 'design title', 'old', 'OPEN', 'unrecorded-branch', 'a' * 40, 'b' * 40, ()
    )
    design_body = _valid_body(OTHER, closes=False)

    design_url = pr.edit_pull(on, design_pull, body=design_body)

    assert design_url == f'https://github.com/{CODE}/pull/{design_pull}'
    assert on.requests[design_pull].title == 'design title'
    assert on.requests[design_pull].body == design_body


# -- CLI and builder hook -----------------------------------------------------


def test_cli_dispatch_pr_open_and_edit_run_without_dispatch_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, on: MemoryForge
) -> None:
    _claim(on, ISSUE, closes=True)
    monkeypatch.delenv(cli.SESSION, raising=False)
    monkeypatch.setattr(cli, 'Gh', lambda: on)
    body_file = tmp_path / 'body.md'
    _ = body_file.write_text(_valid_body())

    assert (
        cli.main(['pr', 'open', '--head', BRANCH, '--title', 'first title', '--body-file', str(body_file)]) == cli.DONE
    )
    assert capsys.readouterr().out.strip() == f'https://github.com/{CODE}/pull/1'

    assert cli.main(['pr', 'edit', '1', '--title', 'revised title']) == cli.DONE
    assert capsys.readouterr().out.strip() == f'https://github.com/{CODE}/pull/1'
    assert on.requests[1].title == 'revised title'

    assert cli.main(['pr', 'edit', '1']) == cli.REFUSED
    assert cli.main(['pr', 'open', '--head', 'unclaimed-branch', '--title', 'x', '--body-file', str(body_file)]) == (
        cli.REFUSED
    )


@pytest.mark.parametrize(
    'command',
    [
        f'mise x uv -- uv run dispatch pr open --head {BRANCH} --title "work" --body-file body.md',
        'mise x uv -- uv run dispatch pr edit 4910 --body-file body.md',
    ],
)
def test_builder_refusals_allows_dispatch_pr_commands(command: str) -> None:
    assert hooks.builder_refusals(command) == []
