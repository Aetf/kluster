"""The forge, as the ledger's operations need it, and the `gh` that reaches it.

Everything the subcommands read or write on GitHub goes through a `Protocol`
naming the part of the forge its step reads, `Forge` or one extending it, so
the cases run against a forge of their own and the real one is reached only
from `Gh`, which holds every call and so satisfies each of them. `Gh` names
the repository on every call: `--repo` where the subcommand takes it, the
path where it is `gh api`. It holds no credential; `gh` authenticates as
whatever account the workstation logged it in as. The local `jj` and `git`
commands the steps run go through `run_local`, whose failure is a
`ForgeError` too.
"""

from __future__ import annotations

import enum
import json
import subprocess as sp
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import quote

#: The ledger: the private repository whose issues are the work (dispatch.md §4).
LEDGER = 'Aetf/kluster-ops'
#: The repository whose pull requests do the work.
CODE = 'Aetf/kluster'
#: The branch every pull request here merges into, whose protection names the required checks.
MAIN = 'main'

#: How long any one `gh` invocation may take. Each is a few API calls, so a
#: slow one is a broken one rather than a big one.
TIMEOUT = 120

#: The most issues or pull requests one listing returns. Far above what the
#: ledger holds open; a listing that reaches it is refused rather than read
#: short.
LISTING_LIMIT = 2000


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
    """Where `gh pr checks` puts a check."""

    PASS = 'pass'
    FAIL = 'fail'
    PENDING = 'pending'
    SKIPPING = 'skipping'
    CANCEL = 'cancel'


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
        """Reopen a closed issue, with a comment."""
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


def _issue(raw: dict[str, Any]) -> Issue:
    milestone = cast(dict[str, Any] | None, raw.get('milestone'))
    return Issue(
        number=int(raw['number']),
        title=str(raw['title']),
        open=str(raw['state']).upper() == 'OPEN',
        labels=frozenset(str(label['name']) for label in cast(list[dict[str, Any]], raw['labels'])),
        milestone=str(milestone['title']) if milestone else None,
    )


#: The fields `_issue` reads, as `--json` takes them.
_ISSUE_FIELDS = 'number,title,state,labels,milestone'


@dataclass(frozen=True)
class Gh:
    """The forge through the `gh` on `PATH`, which `mise x` makes the pinned one."""

    def _run(self, args: Sequence[str], *, stdin: str | None = None) -> str:
        """One `gh` command, its standard output, and its failure turned into a `ForgeError`.

        The refusal quotes the last line of standard error, or of standard
        output where that is empty, and no secret can reach either: what these
        commands print is the ledger's issues, comments and milestones, the
        code repository's pull requests, labels, workflow runs, branch
        protection and the commits `main` moved between, and the URL of an
        issue filed or edited or a comment written, all of which the caller
        reads anyway;
        `gh` prints its own credential only from its `auth` commands, which
        nothing here runs.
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

    def _listing(self, args: Sequence[str]) -> list[dict[str, Any]]:
        listed = cast(list[dict[str, Any]], self._json([*args, '--limit', str(LISTING_LIMIT)]))
        if len(listed) >= LISTING_LIMIT:
            raise ForgeError(f'`gh {" ".join(args)}` reached its limit of {LISTING_LIMIT}; the listing may be short')
        return listed

    def issue(self, number: int) -> Issue:
        return _issue(self._json(['issue', 'view', str(number), '--repo', LEDGER, '--json', _ISSUE_FIELDS]))

    def issues(self, *, label: str | None = None, milestone: str | None = None, closed: bool = False) -> list[Issue]:
        args = ['issue', 'list', '--repo', LEDGER, '--state', 'all' if closed else 'open', '--json', _ISSUE_FIELDS]
        if label is not None:
            args += ['--label', label]
        if milestone is not None:
            args += ['--milestone', milestone]
        return [_issue(raw) for raw in self._listing(args)]

    def milestones(self) -> list[Milestone]:
        pages = cast(
            list[list[dict[str, Any]]],
            self._json(['api', '--paginate', '--slurp', f'repos/{LEDGER}/milestones?state=all&per_page=100']),
        )
        return [
            Milestone(title=str(raw['title']), open=raw['state'] == 'open', description=str(raw['description'] or ''))
            for page in pages
            for raw in page
        ]

    def comments(self, number: int) -> list[Comment]:
        raw = cast(dict[str, Any], self._json(['issue', 'view', str(number), '--repo', LEDGER, '--json', 'comments']))
        return [
            Comment(body=str(comment['body']), mine=comment['viewerDidAuthor'] is True)
            for comment in cast(list[dict[str, Any]], raw['comments'])
        ]

    def comment(self, number: int, body: str) -> None:
        _ = self._run(['issue', 'comment', str(number), '--repo', LEDGER, '--body-file', '-'], stdin=body)

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        args = ['issue', 'edit', str(number), '--repo', LEDGER]
        for label in add:
            args += ['--add-label', label]
        for label in remove:
            args += ['--remove-label', label]
        _ = self._run(args)

    def create(self, *, title: str, body: str, labels: Sequence[str], milestone: str) -> str:
        args = ['issue', 'create', '--repo', LEDGER, '--title', title, '--body-file', '-', '--milestone', milestone]
        for label in labels:
            args += ['--label', label]
        return self._run(args, stdin=body).strip()

    def pulls(self) -> list[Pull]:
        listed = self._listing(
            ['pr', 'list', '--repo', CODE, '--state', 'open', '--json', 'number,body,files,changedFiles,author']
        )
        return [
            Pull(
                number=int(raw['number']),
                body=str(raw['body']),
                files=self._files(raw),
                by_bot=bool(cast(dict[str, Any], raw['author']).get('is_bot')),
            )
            for raw in listed
        ]

    def _files(self, raw: dict[str, Any]) -> frozenset[str]:
        """Every path a listed pull request changes.

        The listing carries a pull request's first hundred files only, so one
        that changes more is read again through the REST endpoint, which pages
        through all of them.
        """
        files = frozenset(str(f['path']) for f in cast(list[dict[str, Any]], raw['files']))
        if len(files) >= int(raw['changedFiles']):
            return files
        pages = cast(
            list[list[dict[str, Any]]],
            self._json(['api', '--paginate', '--slurp', f'repos/{CODE}/pulls/{raw["number"]}/files?per_page=100']),
        )
        return frozenset(str(f['filename']) for page in pages for f in page)

    def pull_request(self, number: int) -> PullRequest:
        fields = 'number,title,body,state,headRefName,headRefOid,baseRefOid,comments,changedFiles,isDraft,baseRefName'
        raw = cast(dict[str, Any], self._json(['pr', 'view', str(number), '--repo', CODE, '--json', fields]))
        return PullRequest(
            number=int(raw['number']),
            title=str(raw['title']),
            body=str(raw['body']),
            state=str(raw['state']).upper(),
            branch=str(raw['headRefName']),
            head=str(raw['headRefOid']),
            base=str(raw['baseRefOid']),
            comments=tuple(
                Comment(body=str(c['body']), mine=c['viewerDidAuthor'] is True)
                for c in cast(list[dict[str, Any]], raw['comments'])
            ),
            changed_files=int(raw['changedFiles']),
            draft=raw['isDraft'] is True,
            into=str(raw['baseRefName']),
        )

    def discussed(self, since: datetime) -> list[tuple[int, str]]:
        # The endpoint lists the comments of issues and pull requests alike, and only the page's URL tells them apart.
        moment = since.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
        pages = cast(
            list[list[dict[str, Any]]],
            self._json(['api', '--paginate', '--slurp', f'repos/{CODE}/issues/comments?since={moment}&per_page=100']),
        )
        return [
            (int(str(raw['issue_url']).rsplit('/', 1)[1]), str(raw['body']))
            for page in pages
            for raw in page
            if '/pull/' in str(raw['html_url'])
        ]

    def landing(self, number: int) -> Landing | None:
        raw = cast(dict[str, Any], self._json(['api', f'repos/{CODE}/pulls/{number}']))
        if raw['merged_at'] is None:
            return None
        return Landing(base=str(raw['base']['sha']), tip=str(raw['merge_commit_sha']))

    def required_checks(self, number: int) -> list[Check]:
        return self._checks(number, '--required')

    def checks(self, number: int) -> list[Check]:
        return self._checks(number)

    def _checks(self, number: int, *narrowed: str) -> list[Check]:
        """The checks `gh pr checks` reports at the pull request's head, `narrowed` by its flags."""
        args = ['pr', 'checks', str(number), '--repo', CODE, *narrowed, '--json', 'name,bucket,link,workflow']
        try:
            done = sp.run(['gh', *args], capture_output=True, text=True, timeout=TIMEOUT, check=False)
        except (OSError, sp.TimeoutExpired) as exc:
            raise ForgeError(f'`gh {" ".join(args)}` did not run: {exc}') from exc
        # The JSON is read whatever the exit status, which is not a verdict on
        # the checks; a run that prints none is no check reported only where
        # its error says so.
        try:
            raw = cast(list[dict[str, Any]], json.loads(done.stdout))
        except json.JSONDecodeError:
            if 'no ' in done.stderr and 'checks reported' in done.stderr:
                return []
            raise ForgeError(f'`gh {" ".join(args)}` failed: {done.stderr.strip() or done.returncode}') from None
        try:
            return [
                Check(
                    name=str(c['name']),
                    bucket=Bucket(c['bucket']),
                    link=str(c.get('link') or ''),
                    workflow=str(c.get('workflow') or ''),
                )
                for c in raw
            ]
        except (KeyError, ValueError) as exc:
            raise ForgeError(f'`gh {" ".join(args)}` answered in a shape this module does not read: {exc}') from exc

    def required_contexts(self) -> frozenset[str]:
        raw = cast(
            dict[str, Any], self._json(['api', f'repos/{CODE}/branches/{MAIN}/protection/required_status_checks'])
        )
        return frozenset(str(context) for context in cast(list[object], raw['contexts']))

    def defines_label(self, label: str) -> bool:
        pages = cast(
            list[list[dict[str, Any]]],
            self._json(['api', '--paginate', '--slurp', f'repos/{CODE}/labels?per_page=100']),
        )
        return any(raw['name'] == label for page in pages for raw in page)

    def carriers(self, label: str) -> list[Carrier]:
        pages = cast(
            list[list[dict[str, Any]]],
            self._json(['api', '--paginate', '--slurp', f'repos/{CODE}/pulls?state=open&per_page=100']),
        )
        return [
            Carrier(number=int(raw['number']), head=str(raw['head']['sha']), updated=str(raw['updated_at']))
            for page in pages
            for raw in page
            if any(carried['name'] == label for carried in cast(list[dict[str, Any]], raw['labels']))
        ]

    def labeled(self, number: int, label: str) -> LabelEvent | None:
        pages = cast(
            list[list[dict[str, Any]]],
            self._json(['api', '--paginate', '--slurp', f'repos/{CODE}/issues/{number}/events?per_page=100']),
        )
        events = [
            LabelEvent(at=str(raw['created_at']), id=int(raw['id']))
            for page in pages
            for raw in page
            if raw['event'] == 'labeled' and raw['label']['name'] == label
        ]
        return max(events, default=None)

    def label_pull(self, number: int, label: str) -> None:
        _ = self._run(['api', f'repos/{CODE}/issues/{number}/labels', '-f', f'labels[]={label}'])

    def unlabel_pull(self, number: int, label: str) -> None:
        _ = self._run(['api', '-X', 'DELETE', f'repos/{CODE}/issues/{number}/labels/{quote(label, safe="")}'])

    def _main(self) -> tuple[str, str]:
        """The node id of `MAIN`'s ref, and the full SHA of its tip."""
        owner, name = CODE.split('/')
        query = (
            'query($owner:String!,$name:String!,$ref:String!)'
            '{repository(owner:$owner,name:$name){ref(qualifiedName:$ref){id target{oid}}}}'
        )
        variables = ['-f', f'owner={owner}', '-f', f'name={name}', '-f', f'ref=refs/heads/{MAIN}']
        ref = self._json(['api', 'graphql', '-f', f'query={query}', *variables])['data']['repository']['ref']
        return str(ref['id']), str(ref['target']['oid'])

    def main(self) -> str:
        return self._main()[1]

    def fast_forward(self, commit: str) -> None:
        ref, _ = self._main()
        mutation = (
            'mutation($ref:ID!,$commit:GitObjectID!)'
            '{updateRef(input:{refId:$ref,oid:$commit,force:false}){ref{target{oid}}}}'
        )
        _ = self._run(['api', 'graphql', '-f', f'query={mutation}', '-f', f'ref={ref}', '-f', f'commit={commit}'])

    def updates(self) -> list[Update]:
        raw = cast(
            list[dict[str, Any]],
            self._json(['api', f'repos/{CODE}/activity?ref=refs/heads/{MAIN}&per_page=100']),
        )
        return [Update(before=str(update['before']), after=str(update['after'])) for update in raw]

    def headed(self, commit: str) -> int | None:
        raw = cast(list[dict[str, Any]], self._json(['api', f'repos/{CODE}/commits/{commit}/pulls?per_page=100']))
        return next((int(pull['number']) for pull in raw if pull['head']['sha'] == commit), None)

    def running(self, heads: Collection[str]) -> list[Run]:
        raw = self._json(['api', f'repos/{CODE}/actions/runs?event=pull_request&per_page=100'])
        return [
            Run(id=int(run['id']), name=str(run['name']), head=str(run['head_sha']))
            for run in cast(list[dict[str, Any]], raw['workflow_runs'])
            if run['status'] != 'completed' and run['head_sha'] in heads
        ]

    def cancel(self, run: int) -> None:
        _ = self._run(['api', '-X', 'POST', f'repos/{CODE}/actions/runs/{run}/cancel'])

    def close(self, number: int, comment: str) -> None:
        _ = self._run(['issue', 'close', str(number), '--repo', LEDGER, '--reason', 'completed', '--comment', comment])

    def reopen(self, number: int, comment: str) -> None:
        _ = self._run(['issue', 'reopen', str(number), '--repo', LEDGER, '--comment', comment])
