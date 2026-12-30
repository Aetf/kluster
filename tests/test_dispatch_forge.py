"""`Gh` reaches the forge through a `gh` that serves the REST API and refuses GraphQL.

`_GitHub` answers in the place of the `gh` a machine has. It refuses what the
GitHub proxy of a Claude Code cloud session refuses (the documentation's cloud
environments page, "GitHub proxy"), gives each answer an entity tag, answers
`304` to a read that names the tag of an unchanged one, and counts what the
rest cost. A listing comes a page at a time, and a page names the next, that of
the issues by the entry it comes after. A `304` names none, as GitHub's does
not.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess as sp
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from memory_forge import Clock

from kluster.scripts.dispatch import audit, brief, channel, claim, forge, ledger, products
from kluster.scripts.dispatch.forge import CODE, LEDGER, QUEUE, Bucket, ForgeError, Gh

ISSUE = 917
MILESTONE = 'M4 — legacy retirement'
ACCOUNT = {'login': 'operator', 'type': 'User'}
HEAD = 'a' * 40
BRIEF = """---
issue: 917
role: builder
done: The component merges and the gate passes.
owned: [src/kluster/components/apps/demo/]
closes: true
workspace: b-917-demo
---
Write the component.
"""


@dataclass
class _GitHub:
    """The ledger with one issue in it, and a code repository with one pull request, behind `gh`."""

    issues: dict[int, dict[str, Any]] = field(default_factory=dict[int, dict[str, Any]])
    comments: dict[int, list[dict[str, Any]]] = field(default_factory=dict[int, list[dict[str, Any]]])
    #: What every other path answers.
    answers: dict[str, Any] = field(default_factory=dict[str, Any])
    #: The requests that count against the account's hourly budget.
    spent: list[str] = field(default_factory=list[str])
    #: The issues whose last change of a label the listing by label does not hold yet.
    late: set[int] = field(default_factory=set[int])
    #: Called once, as a page of a listing has been given: what changes between two of them.
    between: Callable[[], object] | None = None
    #: How many changes of an issue's state are refused before one is made.
    refusing: int = 0
    #: When each comment is written, and each label goes on: the clock its users wait on.
    clock: Clock = field(default_factory=Clock)
    #: Every write request's (method, path, payload) as received.
    writes: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list[tuple[str, str, dict[str, Any]]])

    def __post_init__(self) -> None:
        self.issue(ISSUE, 'area/cluster', 'kind/task')
        self.answers = {
            'user': ACCOUNT,
            f'repos/{LEDGER}/milestones': [{'number': 4, 'title': MILESTONE, 'state': 'open', 'description': None}],
            f'repos/{LEDGER}/labels': [{'name': name} for name in ('area/cluster', 'kind/task', ledger.CLAIMED)],
            f'repos/{CODE}/pulls': [
                {
                    'number': 5,
                    'body': None,
                    'user': ACCOUNT,
                    'head': {'sha': HEAD, 'ref': 'b-5-change'},
                    'labels': [],
                    'merged_at': None,
                    'updated_at': '',
                }
            ],
            f'repos/{CODE}/issues': [],
            f'repos/{CODE}/pulls/5': {'number': 5, 'head': {'sha': HEAD}},
            f'repos/{CODE}/pulls/5/files': [{'filename': 'README.md'}],
            f'repos/{CODE}/issues/comments': [],
            f'repos/{CODE}/issues/events': [],
            f'repos/{LEDGER}/issues/events': [],
        }

    def issue(self, number: int, *labels: str) -> None:
        self.issues[number] = {
            'id': 3_000_000_000 + number,
            'repository_url': f'https://api.github.com/repos/{LEDGER}',
            'number': number,
            'title': 'a task',
            'state': 'open',
            'labels': [{'name': name} for name in labels],
            'milestone': {'title': MILESTONE},
            'comments': 0,
        }
        self.comments[number] = []

    def say(self, number: int, body: str) -> None:
        id_ = 1 + sum(map(len, self.comments.values()))
        page = f'https://github.com/{LEDGER}/issues/{number}'
        self.comments[number].append(
            {
                'id': id_,
                'body': body,
                'user': ACCOUNT,
                'created_at': f'{self.clock.now:%Y-%m-%dT%H:%M:%SZ}',
                'updated_at': f'{self.clock.now:%Y-%m-%dT%H:%M:%SZ}',
                'issue_url': f'https://api.github.com/repos/{LEDGER}/issues/{number}',
                'html_url': f'{page}#issuecomment-{id_}',
            }
        )
        self.issues[number]['comments'] += 1

    def labeled(self, number: int, label: str) -> None:
        """A label going on an issue, as the ledger lists it among its events."""
        events = self.answers[f'repos/{LEDGER}/issues/events']
        at = f'{self.clock.now:%Y-%m-%dT%H:%M:%SZ}'
        event = {'id': len(events) + 1, 'event': 'labeled', 'label': {'name': label}, 'issue': self.issues[number]}
        events.insert(0, {**event, 'created_at': at})

    def labels(self, number: int) -> set[str]:
        return {label['name'] for label in self.issues[number]['labels']}

    def run(self, command: Sequence[str], *, input: str | None = None, **_: object) -> sp.CompletedProcess[str]:  # noqa: A002 -- `subprocess.run`'s own keyword
        gh, api, *rest = command
        assert gh == 'gh'
        if api != 'api' or 'graphql' in rest:
            return self._refused(command, 'GitHub GraphQL is not available from this session', 403)
        method = rest.pop(rest.index('-X') + 1) if '-X' in rest else 'GET'
        path = next(arg for arg in rest if re.match(r'repos/|user', arg))
        if method != 'GET':
            self.spent.append(f'{method} {path}')
            if method == 'PATCH' and self.refusing:
                self.refusing -= 1
                return self._refused(command, 'Server Error', 502)
            answer = self._write(method, unquote(path), json.loads(input) if input else {})
            return sp.CompletedProcess(command, 0, json.dumps(answer), '')
        url = urlsplit(path)
        asked = {key: values[0] for key, values in parse_qs(url.query).items()}
        answer = self._read(url.path, asked)
        if answer is None:
            return self._refused(command, 'Not Found', 404)
        link = ''
        # A page of one commit is a page of its files, beside which the rest of it stands whole.
        if 'per_page' in asked and 'sha' not in answer:
            size, page = int(asked['per_page']), int(asked.get('page', '1'))
            under, listed = (
                next(iter(cast(dict[str, list[Any]], answer).items()))
                if isinstance(answer, dict)
                else ('', cast(list[Any], answer))
            )
            start = size * (page - 1)
            if 'after' in asked:
                start = sum(raw['number'] >= int(asked['after']) for raw in listed)
            part = listed[start : start + size]
            if len(listed) > start + size:
                place = f'&after={part[-1]["number"]}' if url.path == f'repos/{LEDGER}/issues' else ''
                kept = '&'.join(f'{key}={value}' for key, value in asked.items() if key not in ('page', 'after'))
                link = f'Link: <https://api.github.com/{url.path}?{kept}{place}&page={page + 1}>; rel="next"\n'
            answer = {under: part} if under else part
            if self.between is not None:
                between, self.between = self.between, None
                between()
        body = json.dumps(answer)
        tag = f'W/"{hashlib.sha256(body.encode()).hexdigest()}"'
        if f'If-None-Match: {tag}' in rest:
            return sp.CompletedProcess(command, 1, 'HTTP/2.0 304 Not Modified\n\n', 'gh: HTTP 304\n')
        self.spent.append(path)
        return sp.CompletedProcess(command, 0, f'HTTP/2.0 200 OK\nEtag: {tag}\n{link}\n{body}', '')

    @staticmethod
    def _refused(command: Sequence[str], why: str, status: int) -> sp.CompletedProcess[str]:
        return sp.CompletedProcess(command, 1, '', f'gh: {why} (HTTP {status})\n')

    def _read(self, path: str, asked: dict[str, str]) -> Any:
        if path == f'repos/{LEDGER}/issues':
            return [
                raw
                for number, raw in sorted(self.issues.items(), reverse=True)
                if asked['state'] in ('all', raw['state'])
                and ('labels' not in asked or (asked['labels'] in self.labels(number)) != (number in self.late))
            ]
        if found := re.fullmatch(rf'repos/{LEDGER}/issues/(\d+)(/comments)?', path):
            return (self.comments if found[2] else self.issues).get(int(found[1]))
        if path == f'repos/{LEDGER}/issues/comments':
            every = sorted((c for listed in self.comments.values() for c in listed), key=lambda c: c['id'])
            return [comment for comment in every if comment['updated_at'] >= asked['since']]
        if path.endswith('/dependencies/blocked_by'):
            return self.answers.get(path, [])
        return self.answers.get(path)

    def _write(self, method: str, path: str, sent: dict[str, Any]) -> Any:
        self.writes.append((method, path, sent))
        if path == f'repos/{CODE}/pulls' and method == 'POST':
            pulls = cast(list[dict[str, Any]], self.answers[f'repos/{CODE}/pulls'])
            number = max((int(raw['number']) for raw in pulls), default=0) + 1
            created = {
                'number': number,
                'html_url': f'https://github.com/{CODE}/pull/{number}',
                'merged_at': None,
                **sent,
            }
            pulls.append(created)
            self.answers[f'repos/{CODE}/pulls/{number}'] = created
            return created
        if (found := re.fullmatch(rf'repos/{CODE}/pulls/(\d+)', path)) and method == 'PATCH':
            number = int(found[1])
            existing = cast(dict[str, Any], self.answers[path])
            existing |= sent
            return {'number': number, 'html_url': f'https://github.com/{CODE}/pull/{number}', **existing}
        if found := re.fullmatch(rf'repos/{LEDGER}/issues/(\d+)/dependencies/blocked_by', path):
            blocker = next((raw for raw in self.issues.values() if raw['id'] == sent['issue_id']), None)
            assert blocker is not None, 'GitHub finds no issue by that id'
            self.answers.setdefault(path, []).append(blocker)
            return self.issues[int(found[1])]
        if path == f'repos/{LEDGER}/issues':
            number = max(self.issues) + 1
            self.issue(number, *sent['labels'])
            self.issues[number]['milestone'] = {4: {'title': MILESTONE}, None: None}[sent.get('milestone')]
            return {'html_url': f'https://github.com/{LEDGER}/issues/{number}'}
        found = re.fullmatch(rf'repos/{LEDGER}/issues/(\d+)(?:/(comments|labels)(?:/(.+))?)?', path)
        assert found is not None, path
        number = int(found[1])
        if found[2] is None:
            self.issues[number] |= sent
        elif found[2] == 'comments':
            self.say(number, sent['body'])
            return self.comments[number][-1]
        elif method == 'POST':
            self.issues[number]['labels'] += [{'name': name} for name in sent['labels']]
        else:
            self.issues[number]['labels'].remove({'name': found[3]})
        return {}


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> _GitHub:
    served = _GitHub()
    monkeypatch.setattr(forge.sp, 'run', served.run)
    return served


@pytest.fixture
def gh(github: _GitHub, tmp_path: Path) -> Gh:
    return Gh(tmp_path / 'answers', github.clock.wait())


def _claimed(gh: Gh) -> None:
    _ = claim.claim(gh, claim.Dispatch(brief=brief.read(BRIEF.encode()), session='session-a'), ISSUE)


def test_a_session_claims_an_issue_and_ends_its_claim_where_graphql_is_refused(github: _GitHub, gh: Gh) -> None:
    _claimed(gh)

    assert [d.name.workspace for d in ledger.claims(gh).live[ISSUE]] == ['b-917-demo']

    _ = claim.abandon(gh, ISSUE, 'session-a', None)

    assert ledger.CLAIMED not in github.labels(ISSUE)
    assert not ledger.claims(gh).live


def test_an_issue_whose_closing_stopped_at_its_comment_is_closed_with_that_one(github: _GitHub, gh: Gh) -> None:
    github.refusing = 1
    with pytest.raises(ForgeError):
        gh.close(ISSUE, 'Closed by the merge.')

    gh.close(ISSUE, 'Closed by the merge.')

    assert not gh.issue(ISSUE).open
    assert [c.body for c in gh.comments(ISSUE)] == ['Closed by the merge.']


def test_an_audit_of_an_unchanged_ledger_spends_nothing_and_one_of_a_changed_ledger_sees_it(
    github: _GitHub, gh: Gh, tmp_path: Path
) -> None:
    built = products.Products(tmp_path / 'dispatch')
    _claimed(gh)
    first = audit.audit(gh, ['b-917-demo'], built)
    github.spent.clear()

    # Another process: nothing but the kept answers is carried over.
    assert audit.audit(Gh(gh.answers), ['b-917-demo'], built) == first
    assert github.spent == []

    github.issue(918)
    assert [f.about for f in audit.audit(Gh(gh.answers), ['b-917-demo'], built) if f not in first] != []


def test_what_is_added_after_a_full_last_page_is_read(github: _GitHub, gh: Gh) -> None:
    """The full page has not changed, and its kept answer named no next."""
    for n in range(forge.PAGE):
        github.say(ISSUE, f'comment {n}')
    assert len(gh.comments(ISSUE)) == forge.PAGE

    github.say(ISSUE, 'one more')

    assert gh.comments(ISSUE)[-1].body == 'one more'


def test_an_issue_that_leaves_between_two_pages_hides_no_other(github: _GitHub, gh: Gh) -> None:
    """One hidden while its dispatch is live would have the audit name that dispatch's directory for removal."""
    claimed = range(1, forge.PAGE + 2)
    for number in claimed:
        github.issue(number, ledger.CLAIMED)
    github.between = lambda: github.issues.pop(claimed[-1])

    assert {issue.number for issue in gh.issues(label=ledger.CLAIMED, closed=True)} == set(claimed)


@pytest.mark.parametrize('torn', ['', '{"tag": "W/', '[]', '{"tag": "W/\\"0\\""}'])
def test_a_kept_answer_that_does_not_read_is_asked_for_again(gh: Gh, torn: str) -> None:
    before = gh.issue(ISSUE)
    for kept in gh.answers.iterdir():
        _ = kept.write_text(torn)

    assert gh.issue(ISSUE) == before


def test_an_answer_that_cannot_be_kept_is_given_all_the_same(github: _GitHub, tmp_path: Path) -> None:
    _ = github
    _ = (tmp_path / 'file').write_text('')

    assert Gh(tmp_path / 'file').issue(ISSUE).number == ISSUE


def test_a_label_the_ledger_lacks_is_refused_and_files_nothing(github: _GitHub, gh: Gh) -> None:
    with pytest.raises(ForgeError, match='kind/tsak'):
        _ = gh.create(title='a task', body='', labels=['area/cluster', 'kind/tsak'], milestone=MILESTONE)

    assert not [spent for spent in github.spent if spent.startswith('POST')]


@pytest.mark.parametrize('milestone', [MILESTONE, None])
@pytest.mark.usefixtures('github')
def test_an_issue_is_filed_on_a_milestone_or_on_none(gh: Gh, milestone: str | None) -> None:
    url = gh.create(title='a task', body='', labels=['area/cluster', 'kind/task'], milestone=milestone)

    assert gh.issue(int(url.rsplit('/', 1)[1])).milestone == milestone


def test_a_check_is_its_latest_run_in_each_workflow_that_reports_it(github: _GitHub, gh: Gh) -> None:
    def run(id_: int, name: str, suite: int, status: str, conclusion: str | None) -> dict[str, Any]:
        return {
            'id': id_,
            'name': name,
            'check_suite': {'id': suite},
            'status': status,
            'conclusion': conclusion,
            'details_url': None,
        }

    github.answers[f'repos/{CODE}/actions/runs'] = {
        'workflow_runs': [
            {'check_suite_id': 1, 'name': 'checks', 'event': 'pull_request'},
            {'check_suite_id': 2, 'name': 'checks', 'event': 'pull_request'},
            {'check_suite_id': 3, 'name': 'preview', 'event': 'pull_request'},
        ]
    }
    github.answers[f'repos/{CODE}/commits/{HEAD}/check-runs'] = {
        'check_runs': [
            run(14, 'changes', 3, 'in_progress', None),
            run(13, 'alert', 3, 'completed', 'cancelled'),
            run(12, 'checks', 2, 'completed', 'success'),
            run(11, 'alert', 2, 'completed', 'timed_out'),
            run(10, 'checks', 1, 'completed', 'failure'),
        ]
    }

    assert {(c.name, c.workflow, c.bucket) for c in gh.checks(5)} == {
        ('checks', 'checks', Bucket.PASS),
        ('alert', 'checks', Bucket.FAIL),
        ('alert', 'preview', Bucket.CANCEL),
        ('changes', 'preview', Bucket.PENDING),
    }


def test_the_queue_is_in_the_order_in_which_the_label_went_on_last(github: _GitHub, gh: Gh) -> None:
    """Whatever the numbers say, whether the pull request is open, and with one whose event is not listed yet last."""

    def event(id_: int, what: str, label: str, at: str) -> dict[str, Any]:
        return {'id': id_, 'event': what, 'label': {'name': label}, 'created_at': f'2026-12-24T{at}Z'}

    off_and_on = [
        event(1, 'labeled', QUEUE, '08:00:00'),
        event(4, 'unlabeled', QUEUE, '09:00:00'),
        event(5, 'labeled', QUEUE, '11:00:00'),
    ]
    events = {
        5: off_and_on,
        6: [],
        7: [event(2, 'labeled', QUEUE, '10:00:00'), event(9, 'labeled', 'expect-changes', '12:00:00')],
        8: [event(3, 'labeled', QUEUE, '10:00:00')],
    }
    pulls: list[dict[str, Any]] = [{'number': number, 'pull_request': {}} for number in events]
    # The listing by label lacks 8, which only the repository's events have yet.
    github.answers[f'repos/{CODE}/issues'] = [*pulls[:-1], {'number': 9}]
    github.answers[f'repos/{CODE}/issues/events'] = [
        {'issue': {**pulls[-1], 'state': 'closed', 'labels': [{'name': QUEUE}]}}
    ]
    github.answers |= {f'repos/{CODE}/issues/{number}/events': listed for number, listed in events.items()}

    assert gh.queued() == [7, 8, 5, 6]


def test_an_issue_is_listed_by_a_label_as_it_stands_though_the_listing_by_label_is_late(
    github: _GitHub, gh: Gh
) -> None:
    """The label went on 101 and off 102 just now, 103 was closed, and 104 was labeled longer ago than the events go."""
    for number, labels in ((101, ['held']), (102, []), (103, ['held']), (104, ['held'])):
        github.issue(number, *labels)
        github.labeled(number, 'held')
    github.late = {101, 102}
    github.issues[103]['state'] = 'closed'
    events = github.answers[f'repos/{LEDGER}/issues/events']
    events[0] = {'issue': None}  # what it was about is deleted

    assert {issue.number for issue in gh.issues(label='held')} == {101, 104}
    assert {issue.number for issue in gh.issues(label='held', closed=True)} == {101, 103, 104}


def test_a_required_check_that_is_not_reported_yet_is_pending(github: _GitHub, gh: Gh) -> None:
    """`checks` is reported once every job it needs has ended, minutes after the previews."""
    github.answers[f'repos/{CODE}/branches/main'] = {
        'protection': {'required_status_checks': {'contexts': ['checks', 'changes']}}
    }
    github.answers[f'repos/{CODE}/actions/runs'] = {'workflow_runs': []}
    changes = {'id': 1, 'name': 'changes', 'check_suite': {'id': 3}, 'details_url': None}
    github.answers[f'repos/{CODE}/commits/{HEAD}/check-runs'] = {
        'check_runs': [{**changes, 'status': 'completed', 'conclusion': 'success'}]
    }

    assert {(c.name, c.bucket) for c in gh.required_checks(5)} == {
        ('changes', Bucket.PASS),
        ('checks', Bucket.PENDING),
    }


def test_an_issue_is_blocked_by_the_one_linked_to_it(github: _GitHub, gh: Gh) -> None:
    github.issue(ISSUE + 1, 'area/cluster', 'kind/task')

    gh.link(ISSUE + 1, ISSUE)

    # A link may name an issue of another repository too.
    listed = github.answers[f'repos/{LEDGER}/issues/{ISSUE}/dependencies/blocked_by']
    listed.append(github.issues[ISSUE] | {'repository_url': f'https://api.github.com/repos/{CODE}'})

    assert [(issue.repository, issue.number) for issue in gh.blockers(ISSUE)] == [(LEDGER, ISSUE + 1), (CODE, ISSUE)]


def test_the_accounts_of_a_commit_are_read_and_an_address_of_none_is_no_account(github: _GitHub, gh: Gh) -> None:
    renovate = {'login': 'renovate[bot]', 'type': 'Bot'}
    github.answers[f'repos/{CODE}/commits/{HEAD}'] = {'sha': HEAD, 'author': renovate, 'committer': None}

    assert gh.accounts(HEAD) == ('renovate[bot]', '')


def _deploy_run(id_: int, status: str, conclusion: str | None) -> dict[str, Any]:
    at = '2026-12-24T12:00:00Z'
    return {'id': id_, 'head_sha': HEAD, 'status': status, 'conclusion': conclusion, 'run_started_at': at}


def _pending_deployment(environment: str, *, reviewers: list[dict[str, Any]], wait_timer: int = 0) -> dict[str, Any]:
    return {
        'environment': {'name': environment},
        'wait_timer': wait_timer,
        'wait_timer_started_at': '2026-12-24T12:00:00Z' if wait_timer else None,
        'current_user_can_approve': bool(reviewers),
        'reviewers': reviewers,
    }


def test_a_run_of_the_deploy_chain_that_waits_for_an_approval_reads_as_one(github: _GitHub, gh: Gh) -> None:
    """One behind another run is `pending`, and waits for no approval."""
    github.answers[f'repos/{CODE}/actions/workflows/deploy.yml/runs'] = {
        'workflow_runs': [
            _deploy_run(4, 'pending', None),
            _deploy_run(3, 'waiting', None),
            _deploy_run(2, 'completed', 'cancelled'),
            _deploy_run(1, 'completed', 'success'),
        ]
    }
    github.answers[f'repos/{CODE}/actions/runs/3/pending_deployments'] = [
        _pending_deployment('physical', reviewers=[{'type': 'User', 'reviewer': ACCOUNT}])
    ]

    assert [(deploy.id, deploy.bucket, deploy.approval) for deploy in gh.chain_runs()] == [
        (4, Bucket.PENDING, False),
        (3, Bucket.PENDING, True),
        (2, Bucket.CANCEL, False),
        (1, Bucket.PASS, False),
    ]
    assert github.spent == [
        f'repos/{CODE}/actions/workflows/deploy.yml/runs?branch=main&per_page={forge.PAGE}',
        f'repos/{CODE}/actions/runs/3/pending_deployments',
    ]


@pytest.mark.parametrize(
    'pending',
    [
        pytest.param([], id='empty'),
        pytest.param([_pending_deployment('physical-plan', reviewers=[])], id='ungated-without-reviewers'),
        pytest.param(
            [_pending_deployment('physical-plan', reviewers=[{'type': 'User', 'reviewer': ACCOUNT}])],
            id='ungated-with-reviewers',
        ),
        pytest.param([_pending_deployment('physical', reviewers=[], wait_timer=5)], id='gated-without-reviewers'),
    ],
)
def test_a_waiting_deploy_run_without_a_gated_reviewer_does_not_read_as_approval(
    github: _GitHub, gh: Gh, pending: list[dict[str, Any]]
) -> None:
    github.answers[f'repos/{CODE}/actions/workflows/deploy.yml/runs'] = {
        'workflow_runs': [_deploy_run(3, 'waiting', None)]
    }
    github.answers[f'repos/{CODE}/actions/runs/3/pending_deployments'] = pending

    assert [(deploy.id, deploy.bucket, deploy.approval) for deploy in gh.chain_runs()] == [(3, Bucket.PENDING, False)]


def test_non_waiting_deploy_runs_do_not_query_pending_deployments(github: _GitHub, gh: Gh) -> None:
    github.answers[f'repos/{CODE}/actions/workflows/deploy.yml/runs'] = {
        'workflow_runs': [
            _deploy_run(5, 'queued', None),
            _deploy_run(4, 'in_progress', None),
            _deploy_run(3, 'pending', None),
            _deploy_run(2, 'completed', 'cancelled'),
            _deploy_run(1, 'completed', 'success'),
        ]
    }

    assert [(deploy.id, deploy.bucket, deploy.approval) for deploy in gh.chain_runs()] == [
        (5, Bucket.PENDING, False),
        (4, Bucket.PENDING, False),
        (3, Bucket.PENDING, False),
        (2, Bucket.CANCEL, False),
        (1, Bucket.PASS, False),
    ]
    assert github.spent == [f'repos/{CODE}/actions/workflows/deploy.yml/runs?branch=main&per_page={forge.PAGE}']


def test_two_writes_are_a_second_apart_and_the_first_waits_for_nothing(github: _GitHub, gh: Gh) -> None:
    """GitHub asks that of a program that writes several times ("Best practices for using the REST API")."""
    began = github.clock.now

    gh.comment(ISSUE, 'the first')
    assert github.clock.now == began

    gh.comment(ISSUE, 'the second')
    assert github.clock.now - began == timedelta(seconds=1)

    github.clock.sleep(60)
    gh.comment(ISSUE, 'one a minute later')
    assert github.clock.now - began == timedelta(seconds=61)

    github.clock.now -= timedelta(minutes=30)
    set_back = github.clock.now
    gh.comment(ISSUE, 'one after the time of day was set back')
    assert github.clock.now - set_back == timedelta(seconds=1)


def test_a_session_that_listens_for_an_hour_in_which_nothing_comes_spends_nothing(github: _GitHub, gh: Gh) -> None:
    github.issue(918, channel.CHANNEL)
    github.say(918, '**session-b → all**\n\nThe first.')
    first = channel.listen(gh, 'session-a', channel.Place.of(github.clock.now), timedelta(0), gh.wait)
    assert [item.text for item in first.items] == ['The first.']
    _ = channel.listen(gh, 'session-a', first.place, timedelta(0), gh.wait)
    github.spent.clear()

    # Another process, given the place alone.
    place = channel.Place.read(str(first.place))
    assert channel.listen(Gh(gh.answers), 'session-a', place, timedelta(hours=1), gh.wait).items == ()
    assert github.spent == []

    github.say(918, '**session-b → all**\n\nThe second.')
    second = channel.listen(gh, 'session-a', place, timedelta(0), gh.wait)
    assert [item.text for item in second.items] == ['The second.']


def test_what_github_does_not_have_is_told_from_a_call_that_failed(github: _GitHub, gh: Gh) -> None:
    with pytest.raises(forge.Gone):
        _ = gh.issue(999999)

    github.refusing = 1
    with pytest.raises(ForgeError) as failed:
        gh.close(ISSUE, 'done')
    assert not isinstance(failed.value, forge.Gone)


def test_a_label_is_read_past_a_page_of_later_events(github: _GitHub, gh: Gh) -> None:
    github.issue(918)
    since = github.clock.now
    github.labeled(ISSUE, 'decision/lgtm')
    for _ in range(forge.PAGE):
        github.labeled(918, 'kind/task')

    assert [change.number for change in gh.relabeled(since) if change.label == 'decision/lgtm'] == [ISSUE]
    assert not gh.relabeled(since + timedelta(seconds=1))


def test_open_pulls_read_branch_and_queued_from_their_listing_with_no_extra_requests(github: _GitHub, gh: Gh) -> None:
    github.answers[f'repos/{CODE}/pulls'] = [
        {
            'number': 5,
            'body': None,
            'user': ACCOUNT,
            'head': {'ref': 'b-5-queued'},
            'labels': [{'name': QUEUE}],
            'merged_at': None,
        },
        {
            'number': 6,
            'body': None,
            'user': ACCOUNT,
            'head': {'ref': 'b-6-other'},
            'labels': [{'name': 'other'}],
            'merged_at': None,
        },
        {'number': 7, 'body': None, 'user': ACCOUNT, 'head': {'ref': 'b-7-plain'}, 'merged_at': None},
    ]
    github.answers |= {f'repos/{CODE}/pulls/{n}/files': [{'filename': f'f{n}.py'}] for n in (5, 6, 7)}

    pulls = gh.pulls()

    assert [(p.number, p.branch, p.queued) for p in pulls] == [
        (5, 'b-5-queued', True),
        (6, 'b-6-other', False),
        (7, 'b-7-plain', False),
    ]
    assert len(github.spent) == 1 + len(pulls)


def test_open_pull_and_edit_pull_use_rest_where_graphql_is_refused(github: _GitHub, gh: Gh) -> None:
    opened = gh.open_pull(head='b-917-demo', title='demo: add it', body='Closes Aetf/kluster-ops#917')

    assert opened == f'https://github.com/{CODE}/pull/6'
    assert github.writes[-1] == (
        'POST',
        f'repos/{CODE}/pulls',
        {'head': 'b-917-demo', 'base': 'main', 'title': 'demo: add it', 'body': 'Closes Aetf/kluster-ops#917'},
    )

    edited_title = gh.edit_pull(6, title='demo: refine it')
    assert edited_title == f'https://github.com/{CODE}/pull/6'
    assert github.writes[-1] == ('PATCH', f'repos/{CODE}/pulls/6', {'title': 'demo: refine it'})

    edited_body = gh.edit_pull(6, body='Updated body')
    assert edited_body == f'https://github.com/{CODE}/pull/6'
    assert github.writes[-1] == ('PATCH', f'repos/{CODE}/pulls/6', {'body': 'Updated body'})


def test_pull_request_reads_queued_from_its_labels_with_no_extra_requests(github: _GitHub, gh: Gh) -> None:
    def pr_payload(number: int, labels: list[dict[str, str]] | None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            'number': number,
            'title': f'change {number}',
            'body': '',
            'state': 'open',
            'merged_at': None,
            'head': {'ref': f'b-{number}', 'sha': HEAD},
            'base': {'ref': 'main', 'sha': HEAD},
            'changed_files': 1,
            'draft': False,
            'merge_commit_sha': None,
            'user': ACCOUNT,
        }
        if labels is not None:
            payload['labels'] = labels
        return payload

    github.answers |= {
        f'repos/{CODE}/pulls/10': pr_payload(10, [{'name': QUEUE}]),
        f'repos/{CODE}/pulls/11': pr_payload(11, [{'name': 'other'}]),
        f'repos/{CODE}/pulls/12': pr_payload(12, None),
        f'repos/{CODE}/issues/10/comments': [],
        f'repos/{CODE}/issues/11/comments': [],
        f'repos/{CODE}/issues/12/comments': [],
    }

    pulls = [gh.pull_request(number) for number in (10, 11, 12)]

    assert [(p.number, p.queued) for p in pulls] == [(10, True), (11, False), (12, False)]
    assert len(github.spent) == 1 + 2 * len(pulls)


def test_merges_keeps_only_merged_closed_pulls(github: _GitHub, gh: Gh) -> None:
    landed = 'b' * 40
    github.answers[f'repos/{CODE}/pulls'] = [
        {
            'number': 10,
            'body': f'Closes {LEDGER}#917',
            'user': ACCOUNT,
            'head': {'sha': HEAD, 'ref': 'b-10-merged'},
            'merge_commit_sha': landed,
            'merged_at': '2026-12-26T00:00:00Z',
        },
        {
            'number': 11,
            'body': None,
            'user': ACCOUNT,
            'head': {'sha': 'c' * 40, 'ref': 'b-11-closed'},
            'merge_commit_sha': None,
            'merged_at': None,
        },
    ]

    assert gh.merges() == [
        forge.Merge(
            number=10,
            body=f'Closes {LEDGER}#917',
            branch='b-10-merged',
            head=HEAD,
            landed=landed,
            by_renovate=False,
        )
    ]


def test_merges_raises_when_a_listing_entry_omits_merged_at(github: _GitHub, gh: Gh) -> None:
    github.answers[f'repos/{CODE}/pulls'] = [
        {
            'number': 10,
            'body': None,
            'user': ACCOUNT,
            'head': {'sha': HEAD, 'ref': 'b-10-missing'},
            'merge_commit_sha': 'b' * 40,
        }
    ]

    with pytest.raises(KeyError, match='merged_at'):
        _ = gh.merges()
