"""The forge, as the ledger's operations need it, and the `gh` that reaches it.

Everything the subcommands read or write on GitHub goes through a `Protocol`
naming the part of the forge its step reads, `Forge` or one extending it, so
the cases run against a forge of their own and the real one is reached only
from `Gh`, which holds every call and so satisfies each of them. Every call is
one `gh api` request of the REST API, whose path names the repository, since
the proxy a session reaches GitHub through may refuse GraphQL, and `gh issue`
and `gh pr` with it. `Gh` holds no credential; `gh` authenticates as whatever
account the machine logged it in as. The local `jj` and `git` commands the
steps run go through `run_local`, whose failure is a `ForgeError` too.

**A read names the answer it holds.** `Gh` keeps the last answer to each read
in a file under `Gh.answers`, with the entity tag GitHub gave it, and asks again
with the tag. GitHub then answers `304`, which costs nothing of the account's
hourly budget, or the new answer (GitHub's "Best practices for using the REST
API"). So no kept answer is used unasked, and one that is stale, torn or gone
costs a request. The files hold what the private ledger holds, so the directory
is its user's alone.
"""

from __future__ import annotations

import enum
import hashlib
import json
import logging
import os
import re
import subprocess as sp
import tempfile
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import quote

log = logging.getLogger(__name__)

#: The ledger: the private repository whose issues are the work (dispatch.md §4).
LEDGER = 'Aetf/kluster-ops'
#: The repository whose pull requests do the work.
CODE = 'Aetf/kluster'
#: The branch every pull request here merges into, whose protection names the required checks.
MAIN = 'main'
#: The state of a pull request that merged.
MERGED = 'MERGED'

#: How long any one `gh` invocation may take. Each is one request, so a slow
#: one is a broken one rather than a big one.
TIMEOUT = 120

#: How many entries a page of a listing holds, the most GitHub gives.
PAGE = 100

#: How long an answer no read has asked for is kept, in seconds.
KEPT = 24 * 60 * 60


class ForgeError(RuntimeError):
    """A call to the forge failed, or answered in a shape this module does not read."""


def run_local(
    command: Sequence[str], root: Path, *, timeout: float, stdin: str | None = None, answers: Collection[int] = (0,)
) -> str:
    """The standard output of a local `jj` or `git` `command` run in the checkout at `root`.

    A command that does not start, does not finish within `timeout`
    seconds, or exits with a status `answers` does not hold raises
    `ForgeError` with its standard error.
    """
    try:
        done = sp.run(
            list(command), cwd=root, input=stdin, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, sp.TimeoutExpired) as exc:
        raise ForgeError(f'`{" ".join(command)}` did not run: {exc}') from exc
    if done.returncode not in answers:
        raise ForgeError(f'`{" ".join(command)}` failed: {done.stderr.strip() or done.returncode}')
    return done.stdout


@dataclass(frozen=True)
class Issue:
    """An issue of the ledger, as much of it as the preconditions read."""

    number: int
    title: str
    open: bool
    labels: frozenset[str]
    #: The milestone's title, or None for an issue on none.
    milestone: str | None


@dataclass(frozen=True)
class Milestone:
    """A milestone of the ledger."""

    title: str
    open: bool
    description: str


@dataclass(frozen=True)
class Comment:
    """A comment on a ledger issue."""

    body: str
    #: Whether the account `gh` runs as wrote it.
    mine: bool


@dataclass(frozen=True)
class Pull:
    """An open pull request of the code repository."""

    number: int
    body: str
    #: Every path the pull request changes.
    files: frozenset[str]
    #: Whether a bot account opened it, which no session can be (dispatch.md §1).
    by_bot: bool


@dataclass(frozen=True)
class PullRequest:
    """A pull request of the code repository, read whole."""

    number: int
    title: str
    body: str
    #: `OPEN`, `MERGED` or `CLOSED`.
    state: str
    branch: str
    #: The full SHA of its head on the forge.
    head: str
    #: The full SHA of the tip of the branch it merges into, as the forge last saw it.
    base: str
    comments: tuple[Comment, ...]
    #: How many files it changes against its base.
    changed_files: int = 0
    #: Whether it is a draft, which the forge itself merges for nobody.
    draft: bool = False
    #: The branch it asks to merge into.
    into: str = MAIN

    @property
    def url(self) -> str:
        return f'https://github.com/{CODE}/pull/{self.number}'


@dataclass(frozen=True)
class Landing:
    """Where a merged pull request landed on the branch it merged into."""

    #: The full SHA of the commit it landed on. As the forge gives it, it is the commit below everything that landed
    #: in the same update of the branch, other pull requests' among it (`merge.starts_after`).
    base: str
    #: The full SHA of the last commit it put there: its own head where the branch was fast-forwarded over it, and one
    #: the forge wrote anew where the forge rebased it.
    tip: str


@dataclass(frozen=True)
class Update:
    """The branch `MAIN` moving from one commit to another, by their full SHAs."""

    before: str
    after: str


@dataclass(frozen=True)
class Run:
    """A run of a workflow on a pull request that has not ended."""

    id: int
    name: str
    #: The full SHA of the head it runs at.
    head: str


class Bucket(enum.StrEnum):
    """What a check has come to."""

    PASS = 'pass'
    FAIL = 'fail'
    PENDING = 'pending'
    SKIPPING = 'skipping'
    CANCEL = 'cancel'


#: The query of the page a `Link` header names as the next.
_NEXT = re.compile(r'\?([^>]*)>; rel="next"')

#: What a check run that is over came to, by its conclusion; any other is a failure.
_CONCLUDED = {
    'success': Bucket.PASS,
    'neutral': Bucket.SKIPPING,
    'skipped': Bucket.SKIPPING,
    'cancelled': Bucket.CANCEL,
}


@dataclass(frozen=True)
class Check:
    """A check of a pull request, as reported at its head."""

    name: str
    bucket: Bucket
    #: The page of the run that reports it, where the forge names one.
    link: str = ''
    #: The name of the workflow that run is of.
    workflow: str = ''


@dataclass(frozen=True)
class Carrier:
    """An open pull request of the code repository that carries a label, as one listing reads it."""

    number: int
    #: The full SHA of its head on the forge.
    head: str
    #: When the forge last changed it, as it writes the time. A label put on or taken off moves it.
    updated: str


@dataclass(frozen=True, order=True)
class LabelEvent:
    """A label going onto a pull request, ordered as the forge ordered it."""

    #: When, by the forge's clock, in the one format it writes, which sorts as text.
    at: str
    #: The event's id, which orders two of the same second.
    id: int


@dataclass(frozen=True)
class Wait:
    """How `dispatch merge` waits: a bound on each wait on the forge's answers and on the checks, and the pauses.

    The wait for the turn (`turn`) has no bound here. `round` is how long it
    gives the merge ahead at one head, and how long it goes on unread.
    """

    #: For the forge to report the pushed heads, `main`'s tip or a merge, which takes seconds.
    head: float = 5 * 60
    #: For the required checks, which take ten to twenty minutes.
    checks: float = 60 * 60
    #: The pause between two reads in either of those.
    poll: float = 20
    #: The pause between two readings of the queue for the turn, where a turn
    #: lasts the twenty minutes or more of a run of the checks.
    queue: float = 60
    sleep: Callable[[float], None] = field(default=time.sleep)
    clock: Callable[[], float] = field(default=time.monotonic)

    @property
    def round(self) -> float:
        """How long one round of a merge may wait, from its push to its merge."""
        return self.head + self.checks


class Forge(Protocol):
    """The operations the subcommands make. Issue numbers are the ledger's."""

    def issue(self, number: int) -> Issue: ...

    def issues(self, *, label: str | None = None, milestone: str | None = None, closed: bool = False) -> list[Issue]:
        """The open issues, narrowed to a label or a milestone; with `closed`, the closed ones too."""
        ...

    def milestones(self) -> list[Milestone]:
        """Every milestone, open and closed."""
        ...

    def comments(self, number: int) -> list[Comment]:
        """An issue's comments, oldest first."""
        ...

    def comment(self, number: int, body: str) -> None: ...

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None: ...

    def reopen(self, number: int, comment: str) -> None:
        """Reopen a closed issue, once `comment` stands on it, which a call that stopped before may have posted."""
        ...

    def create(self, *, title: str, body: str, labels: Sequence[str], milestone: str) -> str:
        """File an issue; its URL."""
        ...

    def pulls(self) -> list[Pull]:
        """The code repository's open pull requests."""
        ...


class PullForge(Forge, Protocol):
    """The forge, with the pull request read whole."""

    def pull_request(self, number: int) -> PullRequest: ...


def said(forge: Forge, number: int, opening: str) -> bool:
    """Whether a comment of the account's own on issue `number` opens with `opening`."""
    return any(c.mine and c.body.startswith(opening) for c in forge.comments(number))


def _issue(raw: dict[str, Any]) -> Issue:
    milestone = cast(dict[str, Any] | None, raw.get('milestone'))
    return Issue(
        number=int(raw['number']),
        title=str(raw['title']),
        open=str(raw['state']).upper() == 'OPEN',
        labels=frozenset(str(label['name']) for label in cast(list[dict[str, Any]], raw['labels'])),
        milestone=str(milestone['title']) if milestone else None,
    )


def _answers() -> Path:
    """Where this user's reads keep their answers on this machine: under the XDG cache directory."""
    return Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'kluster' / 'forge'


@dataclass(frozen=True)
class Gh:
    """The forge through the `gh` on `PATH`, which `mise x` makes the pinned one."""

    #: The directory the answers are kept in. Every session of a user shares
    #: it, and what is in it may be deleted at any time.
    answers: Path = field(default_factory=_answers)

    def _run(self, args: Sequence[str], *, stdin: str | None = None) -> str:
        """One `gh` command, its standard output, and its failure turned into a `ForgeError`.

        The refusal quotes the last line of standard error, or of standard
        output where that is empty, and no secret can reach either: what these
        commands print is what GitHub holds of the ledger and of the code
        repository, and the account's own public profile, all of which the
        caller reads anyway; `gh` prints its own credential only from its
        `auth` commands, which nothing here runs.
        """
        try:
            completed = sp.run(['gh', *args], input=stdin, capture_output=True, text=True, timeout=TIMEOUT, check=False)
        except FileNotFoundError as exc:
            raise ForgeError('`gh` is not on PATH; run under `mise x`, which puts the pinned one there') from exc
        except sp.TimeoutExpired as exc:
            raise ForgeError(f'`gh {" ".join(args)}` did not finish within {TIMEOUT}s') from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip().splitlines()
            raise ForgeError(f'`gh {" ".join(args)}` failed: {detail[-1] if detail else completed.returncode}')
        return completed.stdout

    def _json(self, args: Sequence[str]) -> Any:
        out = self._run(args)
        try:
            return json.loads(out)
        except json.JSONDecodeError as exc:
            raise ForgeError(f'`gh {" ".join(args)}` printed no JSON: {exc}') from exc

    def _read(self, path: str) -> tuple[Any, str]:
        """What GitHub answers at `path`, and the query of the page it named as the next when it gave that answer."""
        kept = self.answers / hashlib.sha256(path.encode()).hexdigest()
        try:
            held = json.loads(kept.read_text())
            tag, answer, after = str(held['tag']), held['answer'], str(held['next'])
        except (OSError, ValueError, KeyError, TypeError):
            tag, answer, after = '', None, ''
        try:
            # `-i` prints the status line and the headers, then an empty line, then the body.
            printed = self._run(['api', path, '-i', *(['-H', f'If-None-Match: {tag}'] if tag else [])])
        except ForgeError as exc:
            if not tag or not str(exc).endswith('HTTP 304'):
                raise
            with suppress(OSError):
                os.utime(kept)
            return answer, after
        head, _, body = printed.partition('\n\n')
        headers = {
            name.lower(): value.strip() for name, _, value in (line.partition(':') for line in head.splitlines())
        }
        try:
            answer = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ForgeError(f'`gh api {path}` printed no JSON: {exc}') from exc
        link = _NEXT.search(headers.get('link', ''))
        after = link[1] if link else ''
        if 'etag' in headers:
            self._keep(kept, json.dumps({'tag': headers['etag'], 'next': after, 'answer': answer}))
        return answer, after

    def _keep(self, kept: Path, text: str) -> None:
        """Write one answer, whole or not at all, and drop those no read has asked for in `KEPT` seconds.

        An answer that cannot be written costs the next read a request, and
        fails nothing.
        """
        try:
            self.answers.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile('w', dir=self.answers, delete=False) as written:
                _ = written.write(text)
            _ = Path(written.name).replace(kept)
            for other in self.answers.iterdir():
                if other.stat().st_mtime < time.time() - KEPT:
                    other.unlink()
        except OSError as exc:
            log.debug('an answer of the forge was not kept: %s', exc)

    def _get(self, path: str) -> Any:
        return self._read(path)[0]

    def _pages(self, path: str, under: str | None = None) -> list[dict[str, Any]]:
        """Every entry of the listing at `path`, whose answer holds them itself or under the key `under`.

        Each page is a read of its own, and names the next. For the issues
        that is a place in the listing and no count, so an entry that leaves
        between two reads hides no other. A page that has not changed says
        nothing of one that came after it since, so a full one that named none
        is followed by the next all the same.
        """
        first = f'{path}{"&" if "?" in path else "?"}per_page={PAGE}'
        entries: list[dict[str, Any]] = []
        page, pages = first, 1
        while True:
            answer, after = self._read(page)
            listed = cast(list[dict[str, Any]], answer if under is None else answer[under])
            entries += listed
            pages += 1
            if after:
                page = f'{path.partition("?")[0]}?{after}'
            elif len(listed) >= PAGE:
                page = f'{first}&page={pages}'
            else:
                return entries

    def _send(self, method: str, path: str, payload: Mapping[str, object] | None = None) -> str:
        """One write, its `payload` the request's JSON body, and what GitHub answers."""
        if payload is None:
            return self._run(['api', '-X', method, path])
        return self._run(['api', '-X', method, path, '--input', '-'], stdin=json.dumps(payload))

    @cached_property
    def _login(self) -> str:
        """The account `gh` runs as."""
        return str(self._get('user')['login'])

    def issue(self, number: int) -> Issue:
        return _issue(self._get(f'repos/{LEDGER}/issues/{number}'))

    def issues(self, *, label: str | None = None, milestone: str | None = None, closed: bool = False) -> list[Issue]:
        # GitHub narrows a listing to a milestone by its number alone, and lists pull requests among the issues.
        narrowed = f'&labels={quote(label, safe="")}' if label is not None else ''
        listed = self._pages(f'repos/{LEDGER}/issues?state={"all" if closed else "open"}{narrowed}')
        issues = [_issue(raw) for raw in listed if 'pull_request' not in raw]
        return [issue for issue in issues if milestone in (None, issue.milestone)]

    def milestones(self) -> list[Milestone]:
        return [
            Milestone(title=str(raw['title']), open=raw['state'] == 'open', description=str(raw['description'] or ''))
            for raw in self._pages(f'repos/{LEDGER}/milestones?state=all')
        ]

    def comments(self, number: int) -> list[Comment]:
        return self._comments(LEDGER, number)

    def _comments(self, repository: str, number: int) -> list[Comment]:
        """The comments of an issue or a pull request of `repository`, oldest first."""
        return [
            Comment(body=str(raw['body']), mine=raw['user']['login'] == self._login)
            for raw in self._pages(f'repos/{repository}/issues/{number}/comments')
        ]

    def comment(self, number: int, body: str) -> None:
        _ = self._send('POST', f'repos/{LEDGER}/issues/{number}/comments', {'body': body})

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        labels = f'repos/{LEDGER}/issues/{number}/labels'
        if add:
            _ = self._send('POST', labels, {'labels': list(add)})
        for label in remove:
            _ = self._send('DELETE', f'{labels}/{quote(label, safe="")}')

    def create(self, *, title: str, body: str, labels: Sequence[str], milestone: str) -> str:
        # GitHub makes a label an issue names that the repository lacks, so a misspelled one is refused here.
        unknown = sorted(set(labels) - self._labels(LEDGER))
        if unknown:
            raise ForgeError(f'{LEDGER} has no label {", ".join(unknown)}')
        listed = self._pages(f'repos/{LEDGER}/milestones?state=open')
        number = next((raw['number'] for raw in listed if raw['title'] == milestone), None)
        if number is None:
            raise ForgeError(f'{LEDGER} has no open milestone {milestone!r}')
        issue = {'title': title, 'body': body, 'labels': list(labels), 'milestone': number}
        return str(json.loads(self._send('POST', f'repos/{LEDGER}/issues', issue))['html_url'])

    def _labels(self, repository: str) -> set[str]:
        return {str(raw['name']) for raw in self._pages(f'repos/{repository}/labels')}

    def pulls(self) -> list[Pull]:
        return [
            Pull(
                number=int(raw['number']),
                body=str(raw['body'] or ''),
                files=frozenset(
                    str(changed['filename']) for changed in self._pages(f'repos/{CODE}/pulls/{raw["number"]}/files')
                ),
                by_bot=raw['user']['type'] == 'Bot',
            )
            for raw in self._pages(f'repos/{CODE}/pulls?state=open')
        ]

    def pull_request(self, number: int) -> PullRequest:
        raw = self._get(f'repos/{CODE}/pulls/{number}')
        return PullRequest(
            number=int(raw['number']),
            title=str(raw['title']),
            body=str(raw['body'] or ''),
            state=MERGED if raw['merged_at'] is not None else str(raw['state']).upper(),
            branch=str(raw['head']['ref']),
            head=str(raw['head']['sha']),
            base=str(raw['base']['sha']),
            comments=tuple(self._comments(CODE, number)),
            changed_files=int(raw['changed_files']),
            draft=raw['draft'] is True,
            into=str(raw['base']['ref']),
        )

    def discussed(self, since: datetime) -> list[tuple[int, str]]:
        # The endpoint lists the comments of issues and pull requests alike, and only the page's URL tells them apart.
        moment = since.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
        return [
            (int(str(raw['issue_url']).rsplit('/', 1)[1]), str(raw['body']))
            for raw in self._pages(f'repos/{CODE}/issues/comments?since={moment}')
            if '/pull/' in str(raw['html_url'])
        ]

    def landing(self, number: int) -> Landing | None:
        raw = self._get(f'repos/{CODE}/pulls/{number}')
        if raw['merged_at'] is None:
            return None
        return Landing(base=str(raw['base']['sha']), tip=str(raw['merge_commit_sha']))

    def required_checks(self, number: int) -> list[Check]:
        # Read off the branch, since its protection's own page takes a token that reads the repository's administration.
        protection = self._get(f'repos/{CODE}/branches/{MAIN}')['protection']['required_status_checks']
        required = {str(context) for context in protection['contexts']}
        reported = [check for check in self.checks(number) if check.name in required]
        return reported + [Check(name, Bucket.PENDING) for name in sorted(required - {c.name for c in reported})]

    def checks(self, number: int) -> list[Check]:
        """The latest run of each check at the pull request's head.

        A check run names no workflow, and shares a check suite with the
        workflow run that made it. Two workflows, or two events of one, may
        each report a check of one name, and each stands.
        A commit status is not read, so whatever `main` requires has to be a
        check run.
        """
        head = self._get(f'repos/{CODE}/pulls/{number}')['head']['sha']
        runs = self._pages(f'repos/{CODE}/actions/runs?head_sha={head}', under='workflow_runs')
        made = {run['check_suite_id']: (str(run['name']), str(run['event'])) for run in runs}
        latest: dict[tuple[str, str, str], Check] = {}
        reported = self._pages(f'repos/{CODE}/commits/{head}/check-runs', under='check_runs')
        for raw in sorted(reported, key=lambda raw: int(raw['id'])):
            name = str(raw['name'])
            workflow, event = made.get(raw['check_suite']['id'], ('', ''))
            over = raw['status'] == 'completed'
            bucket = _CONCLUDED.get(str(raw['conclusion']), Bucket.FAIL) if over else Bucket.PENDING
            latest[name, workflow, event] = Check(name, bucket, link=str(raw['details_url'] or ''), workflow=workflow)
        return list(latest.values())

    def defines_label(self, label: str) -> bool:
        return label in self._labels(CODE)

    def carriers(self, label: str) -> list[Carrier]:
        return [
            Carrier(number=int(raw['number']), head=str(raw['head']['sha']), updated=str(raw['updated_at']))
            for raw in self._pages(f'repos/{CODE}/pulls?state=open')
            if any(carried['name'] == label for carried in raw['labels'])
        ]

    def labeled(self, number: int, label: str) -> LabelEvent | None:
        events = [
            LabelEvent(at=str(raw['created_at']), id=int(raw['id']))
            for raw in self._pages(f'repos/{CODE}/issues/{number}/events')
            if raw['event'] == 'labeled' and raw['label']['name'] == label
        ]
        return max(events, default=None)

    def label_pull(self, number: int, label: str) -> None:
        _ = self._send('POST', f'repos/{CODE}/issues/{number}/labels', {'labels': [label]})

    def unlabel_pull(self, number: int, label: str) -> None:
        _ = self._send('DELETE', f'repos/{CODE}/issues/{number}/labels/{quote(label, safe="")}')

    def main(self) -> str:
        return str(self._get(f'repos/{CODE}/git/ref/heads/{MAIN}')['object']['sha'])

    def fast_forward(self, commit: str) -> None:
        _ = self._send('PATCH', f'repos/{CODE}/git/refs/heads/{MAIN}', {'sha': commit, 'force': False})

    def updates(self) -> list[Update]:
        raw = cast(list[dict[str, Any]], self._get(f'repos/{CODE}/activity?ref=refs/heads/{MAIN}&per_page={PAGE}'))
        return [Update(before=str(update['before']), after=str(update['after'])) for update in raw]

    def holds(self, commit: str, ancestor: str) -> bool:
        compared = self._get(f'repos/{CODE}/compare/{ancestor}...{commit}?per_page=1')
        return compared['status'] in {'ahead', 'identical'}

    def headed(self, commit: str) -> int | None:
        raw = self._pages(f'repos/{CODE}/commits/{commit}/pulls')
        return next((int(pull['number']) for pull in raw if pull['head']['sha'] == commit), None)

    def running(self, heads: Collection[str]) -> list[Run]:
        raw = self._get(f'repos/{CODE}/actions/runs?event=pull_request&per_page={PAGE}')
        return [
            Run(id=int(run['id']), name=str(run['name']), head=str(run['head_sha']))
            for run in cast(list[dict[str, Any]], raw['workflow_runs'])
            if run['status'] != 'completed' and run['head_sha'] in heads
        ]

    def cancel(self, run: int) -> None:
        _ = self._send('POST', f'repos/{CODE}/actions/runs/{run}/cancel')

    def close(self, number: int, comment: str) -> None:
        if not said(self, number, comment):
            self.comment(number, comment)
        _ = self._send('PATCH', f'repos/{LEDGER}/issues/{number}', {'state': 'closed', 'state_reason': 'completed'})

    def reopen(self, number: int, comment: str) -> None:
        if not said(self, number, comment):
            self.comment(number, comment)
        _ = self._send('PATCH', f'repos/{LEDGER}/issues/{number}', {'state': 'open'})
