"""`dispatch gates`, its deterministic half, over commits of a scratch repository and a forge of the cases' own.

The change is read by the `git` the gates run, from a repository whose base
and head the case commits, so a hunk is placed where `git diff` places it.
The dispatch it is held to is the record `dispatch claim` posts into
`memory_forge`'s forge. The owned-paths pair from the gates design
(Aetf/kluster-ops#917, D§5) is here, with the cases for the host names, the
names of tests and the sweep that make each of them fail without its check.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

import process_sessions
import pytest
from memory_forge import MemoryForge

from kluster.scripts.dispatch import brief, claim, ledger, prcheck, record
from kluster.scripts.dispatch.forge import PullRequest
from kluster.scripts.dispatch.paths import OwnedPath, section_lines
from kluster.scripts.dispatch.prcheck import Check, Git

#: Each git call's bound: a stop-loss, which nothing asserts on.
GIT_TIMEOUT = 10

ISSUE = 909
#: Another claimed issue.
OTHER = 910
PULL = 4909
BRANCH = 'b-909-ops'
SESSION = 'session-of-the-dispatcher'

#: A runbook of three sections under one chapter, each four lines long.
OPERATIONS = '\n'.join(
    [
        '# Operations',
        '',
        '## 3. Running it',
        '',
        *(
            line
            for number in ('3.4', '3.5', '3.6')
            for line in (f'### {number} Step {number}', '', f'What step {number} does.', '')
        ),
    ]
)
BASE = {
    'docs/operations.md': OPERATIONS,
    'docs/physical/gateway.md': '# Gateway\n\nThe device.\n',
    'src/app.py': 'URL = "https://github.com/Aetf/kluster"\n',
    'tests/test_app.py': 'def test_the_address_is_public() -> None: ...\n',
}

#: A description that holds the form apart from what a case puts in it.
BODY = f"""Closes Aetf/kluster-ops#{ISSUE}

## Live

Not provider-facing.

## Fails without

No test: prose.

## Sweep

{{sweep}}

## Gate

Passed.

{{extra}}
"""
SWEEP = '- `step 3\\.5.{0,40}does`: control: "step 3.5 does". Over 3 files.'


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty scratch repository, with the caller's git kept out of it."""
    for name in [name for name in os.environ if name.startswith('GIT_')]:
        monkeypatch.delenv(name)
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    monkeypatch.setenv('HOME', str(tmp_path))
    for role in ('AUTHOR', 'COMMITTER'):
        monkeypatch.setenv(f'GIT_{role}_NAME', 'gates probe')
        monkeypatch.setenv(f'GIT_{role}_EMAIL', 'probe@example.invalid')
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q')
    return repo


def _git(repo: Path, *arguments: str) -> str:
    return process_sessions.run(['git', *arguments], cwd=repo, text=True, check=True, timeout=GIT_TIMEOUT).stdout


def _commit(repo: Path, files: Mapping[str, str | None]) -> str:
    """Write `files` (a `None` deletes the path), commit everything, and return the commit."""
    for name, text in files.items():
        path = repo / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(text)
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-q', '-m', 'a commit')
    return _git(repo, 'rev-parse', 'HEAD').strip()


def _claimed(tmp_path: Path, owned: str) -> MemoryForge:
    """A forge whose issue carries the live record of a builder owning `owned` on `BRANCH`."""
    forge = MemoryForge()
    forge.add(ISSUE, 'area/docs', 'kind/task')
    path = tmp_path / 'brief.md'
    _ = path.write_text(
        f'---\nissue: {ISSUE}\nrole: builder\ndone: The runbook merges.\nowned: {owned}\ncloses: true\n'
        f'branch: {BRANCH}\n---\n\nWrite the runbook.\n'
    )
    dispatch = claim.Dispatch(brief=brief.read(path.read_bytes()), session=SESSION)
    _ = claim.claim(forge, dispatch, ISSUE, text_of=BASE.get)
    return forge


def _gates(
    tmp_path: Path,
    repository: Path,
    head: Mapping[str, str | None],
    *,
    owned: str = '[docs/operations.md#§3.5]',
    sweep: str = SWEEP,
    extra: str = '',
) -> prcheck.Report:
    """The gates' report on a pull request that changes `head` over `BASE`, under a record owning `owned`."""
    base = _commit(repository, BASE)
    tip = _commit(repository, head)
    forge = _claimed(tmp_path, owned)
    body = BODY.format(sweep=sweep, extra=extra)
    forge.requests[PULL] = PullRequest(PULL, 'docs: the runbook', body, 'OPEN', BRANCH, tip, base, ())
    return prcheck.gates(forge, Git(repository), PULL)


def _ledger(tmp_path: Path, *fronts: str) -> MemoryForge:
    """A forge where a brief of each of `fronts` is claimed; one opens with its issue's number."""
    forge = MemoryForge()
    for number in (ISSUE, OTHER):
        forge.add(number, 'area/docs', 'kind/task')
    _claim(forge, tmp_path, *fronts)
    return forge


def _claim(forge: MemoryForge, tmp_path: Path, *fronts: str) -> None:
    path = tmp_path / 'brief.md'
    for front in fronts:
        number, _, rest = front.partition('\n')
        _ = path.write_text(f'---\nissue: {number}\ndone: It is done.\n{rest}\n---\n')
        dispatch = claim.Dispatch(brief=brief.read(path.read_bytes()), session=SESSION)
        _ = claim.claim(forge, dispatch, int(number), text_of=BASE.get)


def _end(forge: MemoryForge, *workspaces: str) -> None:
    """The `end` record a merge posts, naming the dispatch in each of `workspaces` on `BRANCH`, and the label off."""
    ends = tuple(record.Name(workspace, BRANCH) for workspace in workspaces)
    forge.comment(ISSUE, record.Record(event=record.Event.END, session=SESSION, ends=ends).render())
    forge.relabel(ISSUE, remove=[ledger.CLAIMED])


def _front(
    role: str, workspace: str, *, on: int = ISSUE, branch: str = 'null', pr: str = 'null', closes: str = 'true'
) -> str:
    owned = '[]' if branch == pr == 'null' else '[docs/]'
    return f'{on}\nrole: {role}\nowned: {owned}\ncloses: {closes}\nworkspace: {workspace}\nbranch: {branch}\npr: {pr}'


#: The pull request whose dispatch the cases below look for.
OPEN = PullRequest(PULL, 'docs: the runbook', f'Closes Aetf/kluster-ops#{ISSUE}', 'OPEN', BRANCH, '', '', ())


@pytest.mark.parametrize(
    ('fronts', 'opener'),
    [
        ([_front('design', 'tl', branch=BRANCH)], 'tl'),
        ([_front('design', 'tl', pr=str(PULL))], 'tl'),
        ([_front('design', 'tl'), _front('design', 'rfc', branch=BRANCH)], 'rfc'),
        ([_front('builder', 'b', branch=BRANCH), _front('design', 'tl', pr=str(PULL))], 'b'),
        ([_front('builder', 'b', branch=BRANCH), _front('design', 'tl', on=OTHER, pr=str(PULL))], 'b'),
        ([_front('builder', 'b', branch=BRANCH), _front('builder', 'again', branch=BRANCH)], 'again'),
    ],
    ids=[
        'a-design-by-its-branch',
        'a-design-by-its-number',
        'a-design-beside-one-that-opened-none',
        'a-builder-beside-a-design-naming-its-number',
        'a-builder-beside-a-design-of-another-issue-naming-its-number',
        'a-builder-dispatched-again',
    ],
)
def test_the_dispatch_that_opened_a_pull_request_is_found(tmp_path: Path, fronts: list[str], opener: str) -> None:
    assert prcheck.dispatched(_ledger(tmp_path, *fronts), OPEN).opener.name.workspace == opener


@pytest.mark.parametrize(
    'fronts',
    [
        [_front('design', 'one', branch=BRANCH), _front('design', 'two', branch=BRANCH)],
        [_front('design', 'one', branch=BRANCH), _front('builder', 'two', branch=BRANCH)],
        [_front('design', 'one', branch=BRANCH), _front('builder', 'two', on=OTHER, branch=BRANCH)],
        [_front('design', 'one', pr=str(PULL)), _front('design', 'two', pr=str(PULL))],
    ],
    ids=['two-designs', 'a-design-and-a-builder', 'of-two-issues', 'two-designs-by-number'],
)
def test_a_pull_request_two_live_dispatches_name_is_refused_naming_both(tmp_path: Path, fronts: list[str]) -> None:
    with pytest.raises(prcheck.PullUnreadable, match=r'workspace one.*workspace two'):
        _ = prcheck.dispatched(_ledger(tmp_path, *fronts), OPEN)


def test_a_builder_and_a_design_one_end_ended_read_as_the_builders(tmp_path: Path) -> None:
    """Whichever of them the `end` names last."""
    design = _front('design', 'rfc', branch=BRANCH, closes='false')
    forge = _ledger(tmp_path, design, _front('builder', 'accepted', branch=BRANCH, pr=str(PULL)))
    _end(forge, 'accepted', 'rfc')

    found = prcheck.dispatched(forge, OPEN, ended=True)

    assert (found.opener.name.workspace, found.front.closes, found.ended) == ('accepted', True, True)


def test_a_design_naming_a_merged_builders_number_since_takes_nothing_from_it(tmp_path: Path) -> None:
    """The design is live on the builder's issue, and the builder's own merge has ended it."""
    forge = _ledger(tmp_path, _front('builder', 'b', branch=BRANCH, closes='false'))
    _end(forge, 'b')
    _claim(forge, tmp_path, _front('design', 'tl', pr=str(PULL)))

    found = prcheck.dispatched(forge, OPEN, ended=True)

    assert (found.opener.name.workspace, found.front.closes) == ('b', False)


def test_a_merged_pull_request_is_read_on_the_issue_its_description_names(tmp_path: Path) -> None:
    """Another issue is claimed, and a dispatch that ended there named the branch, as each landing of a stack does."""
    forge = _ledger(tmp_path, _front('design', 'tl', pr=str(PULL)), _front('builder', 'b', on=OTHER, branch=BRANCH))
    _ = claim.abandon(forge, OTHER, SESSION, None, dispatch='b')
    _claim(forge, tmp_path, _front('builder', 'next', on=OTHER, branch='b-next'))

    assert prcheck.dispatched(forge, OPEN, ended=True).opener.name.workspace == 'tl'


def test_a_dispatch_amended_to_a_design_is_read_as_the_design(tmp_path: Path) -> None:
    rounds = [
        _front(role, 'one', branch=BRANCH, closes=closes) for role, closes in (('builder', 'false'), ('design', 'true'))
    ]

    assert prcheck.dispatched(_ledger(tmp_path, *rounds), OPEN).front.closes is True


def test_a_design_that_opened_no_pull_request_is_matched_to_none(tmp_path: Path) -> None:
    """The design is live on the issue the description closes, and its record says it closes it."""
    with pytest.raises(prcheck.PullUnreadable, match=f'#{PULL}'):
        _ = prcheck.dispatched(_ledger(tmp_path, _front('design', 'tl')), OPEN)


def _findings(report: prcheck.Report, check: Check) -> list[str]:
    return [finding for found, finding in report.findings if found is check]


def test_a_path_outside_the_brief_and_a_hunk_outside_its_section_are_found(tmp_path: Path, repository: Path) -> None:
    # `docs/physical/gateway.md` is outside the brief, and the brief owns
    # `docs/operations.md` in its §3.5 only.
    report = _gates(
        tmp_path,
        repository,
        {
            'docs/operations.md': OPERATIONS.replace('What step 3.6 does.', 'What step 3.6 does now.'),
            'docs/physical/gateway.md': '# Gateway\n\nThe device, and its overlay.\n',
        },
    )

    assert _findings(report, Check.OWNED) == [
        'docs/operations.md:15–15 lies outside §3.5, lines 9–12 at the base',
        'docs/physical/gateway.md is outside the owned paths',
    ]


def test_a_new_file_the_description_names_and_edits_within_the_section_pass(tmp_path: Path, repository: Path) -> None:
    # §3.5 runs from its heading at line 9 to line 12, the blank line before
    # §3.6: an edit of its line, and lines inserted after its last, are its own.
    edited = OPERATIONS.replace('What step 3.5 does.', 'What step 3.5 does now.').replace(
        '### 3.6', 'Appended.\n\n### 3.6'
    )
    report = _gates(
        tmp_path,
        repository,
        {'docs/operations.md': edited, 'tests/test_runbook.py': 'def test_it() -> None: ...\n'},
        extra='The gate demands a test, and no owned path holds one: `tests/test_runbook.py` is new.',
    )

    assert _findings(report, Check.OWNED) == []
    assert (
        Check.OWNED,
        'tests/test_runbook.py is a new file outside the owned paths, which the description names',
    ) in (report.notes)


#: Runbooks that are bold labels, in a list and in paragraphs, as a line to a case below.
LABELED = """\
# Operations

## 3. Runbooks

-   **§3.4 Resize.** Not **§3.6**, which a sentence names.

-   **§3.5 Rebuild.** The first step.

    **§3.5.1 The second step.** In the item.

    The last step.
-   A note that is no runbook.

**§3.6 Quorum.** A paragraph, whose second line opens with
**§3.4**, a mention.

and another.

**§3.7 Restore.** One line.

```
# a comment, which is no heading
```

#### What it leaves

**§3.8 Twice.** Once.

**§3.8 Twice.** And again.

## 4. Drills

1.  The first drill,
    in two lines.
2.  The second.

After the list.

## 5. Records

**§5 is read last.** A mention of the heading.
"""


@pytest.mark.parametrize(
    ('section', 'found'),
    [
        ('§3', (3, 30)),
        ('§3.4', (5, 6)),
        ('§3.5', (7, 11)),
        ('§3.5.1', (9, 11)),
        ('§3.6', (14, 18)),
        ('§3.7', (19, 24)),
        ('§3.8', None),
        ('§3.9', None),
        ('§4.1', (33, 34)),
        ('§4.2', (35, 36)),
        ('§5', (39, 42)),
        ('What it leaves', (25, 30)),
        ('§3.5: the last step', None),
    ],
)
def test_a_section_ends_where_what_opens_it_does(section: str, found: tuple[int, int] | None) -> None:
    """A label's section ends at the label after it, the heading after it or the end of its list item, the first of them.

    A name two sections go by, or none does, has a reason in place of lines.
    """
    read = section_lines(LABELED, section)
    assert (None if isinstance(read, str) else read) == found


@pytest.mark.parametrize(
    ('before', 'after', 'outside'),
    [
        ('The last step.', 'The last step, once more.', []),
        ('A note that is', 'A note which is', ['docs/runbooks.md:3–3 lies outside §3.5, lines 1–2 at the base']),
    ],
    ids=['inside', 'after-its-list-item'],
)
def test_a_change_is_held_to_the_lines_of_a_runbook_that_is_a_label(
    repository: Path, before: str, after: str, outside: list[str]
) -> None:
    text = '-   **§3.5 Rebuild.** The first step.\n    The last step.\n-   A note that is no runbook.\n'
    base = _commit(repository, {'docs/runbooks.md': text})
    tip = _commit(repository, {'docs/runbooks.md': text.replace(before, after)})
    git = Git(repository)

    findings, _ = prcheck.owned(
        git.statuses(base, tip),
        [OwnedPath.parse('docs/runbooks.md#§3.5')],
        '',
        lambda path: git.hunks(base, tip, path),
        lambda path: git.text(base, path),
    )

    assert findings == outside


def test_an_undisclosed_new_file_is_found(tmp_path: Path, repository: Path) -> None:
    report = _gates(tmp_path, repository, {'tests/test_runbook.py': 'def test_it() -> None: ...\n'})

    assert _findings(report, Check.OWNED) == [
        'tests/test_runbook.py is a new file outside the owned paths, and the description does not name it '
        '(dispatch.md §1.1 item 5)'
    ]


def test_a_host_name_or_address_the_tree_does_not_hold_is_found(tmp_path: Path, repository: Path) -> None:
    # `github.com` is in a file of the tree and `operations.md` in a path of
    # it; the printer's name and address are in neither. Nor are the
    # attributes, whose capital letter says that they name no host.
    report = _gates(
        tmp_path,
        repository,
        {'docs/operations.md': OPERATIONS.replace('What step 3.5 does.', 'What step 3.5 does now.')},
        owned='[docs/]',
        extra=(
            'See https://github.com/Aetf/kluster and `docs/operations.md`; '
            'the printer is printer3.lan at 192.168.40.17 or fd12:3456::17. '
            '`Record.posted` and `kluster.scripts.ledger.Record.posted` are read from it.'
        ),
    )

    assert _findings(report, Check.HOSTS) == [
        f'{name} is named in the description and occurs nowhere in the tree at the head (dispatch.md §1.1 item 6)'
        for name in ('printer3.lan', '192.168.40.17', 'fd12:3456::17')
    ]


@pytest.mark.parametrize(
    ('control', 'found'),
    [('printer3 lan', []), ('printer3.lan', ['printer3.lan'])],
    ids=['in-the-pattern-alone', 'in-its-control-too'],
)
def test_a_name_in_the_sweep_is_a_host_name_outside_its_pattern_only(
    tmp_path: Path, repository: Path, control: str, found: list[str]
) -> None:
    report = _gates(
        tmp_path,
        repository,
        {'docs/operations.md': OPERATIONS + '\n'},
        sweep=f'- `printer3.lan`: control: "{control}". Over 4 files.',
    )

    assert _findings(report, Check.HOSTS) == [
        f'{name} is named in the description and occurs nowhere in the tree at the head (dispatch.md §1.1 item 6)'
        for name in found
    ]


@pytest.mark.parametrize(
    ('named', 'found'),
    [
        ('`test_the_address_is_read`', ['test_the_address_is_read']),
        ('`tests/test_address.py`', ['test_address']),
        ('`test_the_step_runs[once]`', []),
        ('`tests/test_runbook.py`', []),
        ('`test_the_address_is_public`', []),
        ('`tests/test_app.py`', []),
    ],
    ids=['no-case', 'no-module', 'a-case-added', 'a-module-added', 'a-case-removed', 'a-module-removed'],
)
def test_a_test_the_description_names_is_one_of_the_head_or_the_base(
    tmp_path: Path, repository: Path, named: str, found: list[str]
) -> None:
    report = _gates(
        tmp_path,
        repository,
        {'tests/test_app.py': None, 'tests/test_runbook.py': 'async def test_the_step_runs() -> None: ...\n'},
        owned='[tests/]',
        extra=f'See {named}.',
    )

    assert _findings(report, Check.TESTS) == [
        f'{name} is named in the description as a test, and is no function or module of the tree, at the head or at '
        'the base (dispatch.md §1.1 item 6)'
        for name in found
    ]


@pytest.mark.parametrize(
    'body',
    [
        'The modules `tests/test_x*.py`.',
        'The modules `tests/test_x{a,b}.py`.',
        'The cases `test_x…`, `test_y...`, `test_z<case>` and `test_w?`.',
        'A stray ` in one paragraph.\n\nIt is a `case`, test_x of `the module`.',
        '```\npytest -k `test_x`\n```\n',
        '## Sweep\n\n- `test_x.{0,40}holds|test_x`: Control: "test_x holds".\n',
    ],
    ids=['wildcard', 'brace', 'placeholder', 'between-spans', 'fenced', 'sweep'],
)
def test_what_is_no_whole_name_in_a_code_span_is_no_test_the_description_names(body: str) -> None:
    assert prcheck.tests(body, set()) == []


@pytest.mark.parametrize(
    ('sweep', 'found'),
    [
        # `\W{0,N}` cannot cross a word, so this control never fires it: the
        # pattern's silence at the head says nothing (style/README.md).
        (
            '- `step 3\\.5\\W{0,40}does`: control: "step 3.5 then does". Over 4 files.',
            ['`step 3\\.5\\W{0,40}does` does not fire on its control "step 3.5 then does"'],
        ),
        (
            '- `step 3\\.5 forgets`: nothing. Over 4 files.',
            [
                '`step 3\\.5 forgets` finds nothing at the head and names no control it fires on, so its silence '
                'is no evidence (style/README.md, "Comments and docs")'
            ],
        ),
        ('- `step 3\\.5 forgets`: control: “step 3.5 forgets the key”. Over 4 files.', []),
        ('- `what step 3\\.4`: the one sentence of §3.4. Over 4 files.', []),
        (
            'Over 4 files, nothing found.',
            ['`## Sweep` names no pattern as a list item that opens with it in a code span (dispatch.md §1.1)'],
        ),
    ],
    ids=['control-that-does-not-fire', 'silent-without-control', 'silent-with-control', 'pattern-with-hits', 'none'],
)
def test_the_sweep_runs_again_and_a_silent_pattern_needs_a_control_it_fires_on(
    tmp_path: Path, repository: Path, sweep: str, found: list[str]
) -> None:
    report = _gates(tmp_path, repository, {'docs/operations.md': OPERATIONS + '\n'}, sweep=sweep)

    assert _findings(report, Check.SWEEP) == found


def test_the_sweep_folds_the_lines_it_reads(tmp_path: Path, repository: Path) -> None:
    # The claim is wrapped across a line break at the head; read line by line
    # the pattern finds nothing, and with no control that would be a finding.
    wrapped = OPERATIONS.replace('What step 3.5 does.', 'What step 3.5\ndoes.')
    report = _gates(tmp_path, repository, {'docs/operations.md': wrapped}, sweep='- `step 3\\.5 does`. Over 4 files.')

    assert _findings(report, Check.SWEEP) == []
    assert (Check.SWEEP, '`step 3\\.5 does`: 1 file') in report.notes


def test_a_file_the_change_deletes_is_no_host_name(tmp_path: Path, repository: Path) -> None:
    # `gateway.md` reads as a dotted name, and after the deletion only the
    # base's paths hold it.
    report = _gates(
        tmp_path,
        repository,
        {'docs/physical/gateway.md': None},
        owned='[docs/]',
        extra='`gateway.md` moves into the runbook.',
    )

    assert _findings(report, Check.HOSTS) == []


def test_gates_reports_description_form_findings_under_check_description(tmp_path: Path, repository: Path) -> None:
    base = _commit(repository, BASE)
    tip = _commit(repository, {'docs/operations.md': OPERATIONS.replace('What step 3.5 does.', 'What step 3.5 now.')})
    git = Git(repository)

    # Valid description produces no Check.DESCRIPTION findings.
    forge = _claimed(tmp_path, '[docs/operations.md#§3.5]')
    valid_body = BODY.format(sweep=SWEEP, extra='')
    forge.requests[PULL] = PullRequest(PULL, 'docs: runbook', valid_body, 'OPEN', BRANCH, tip, base, ())
    assert _findings(prcheck.gates(forge, git, PULL), Check.DESCRIPTION) == []

    # Missing required section and wrong ledger keyword both report under Check.DESCRIPTION.
    bad_body = valid_body.replace(f'Closes Aetf/kluster-ops#{ISSUE}', f'Refs Aetf/kluster-ops#{ISSUE}').replace(
        '## Live\n\nNot provider-facing.\n', ''
    )
    forge.requests[PULL] = PullRequest(PULL, 'docs: runbook', bad_body, 'OPEN', BRANCH, tip, base, ())
    findings = _findings(prcheck.gates(forge, git, PULL), Check.DESCRIPTION)
    assert any(f'Closes Aetf/kluster-ops#{ISSUE}' in finding for finding in findings)
    assert any('## Live' in finding for finding in findings)

    # A recorded dispatch with `closes: None` reports under Check.DESCRIPTION.
    no_closes = MemoryForge()
    no_closes.add(ISSUE, 'area/docs', 'kind/task')
    front = brief.FrontMatter(
        issue=ISSUE,
        role=brief.Role.BUILDER,
        done='The runbook merges.',
        owned=(OwnedPath.parse('docs/operations.md#§3.5'),),
        closes=None,
        rfc=None,
        workspace=None,
        branch=BRANCH,
        pr=None,
    )
    no_closes.comment(ISSUE, record.Record(event=record.Event.CLAIM, session=SESSION, front=front, start=True).render())
    no_closes.relabel(ISSUE, add=[ledger.CLAIMED])
    no_closes.requests[PULL] = PullRequest(PULL, 'docs: runbook', valid_body, 'OPEN', BRANCH, tip, base, ())
    assert _findings(prcheck.gates(no_closes, git, PULL), Check.DESCRIPTION) == [
        f'the record of #{ISSUE} says nothing of `closes`'
    ]
