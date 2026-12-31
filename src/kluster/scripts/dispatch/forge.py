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

**A `Gh` made with `once` asks for each thing a single time** and gives the
answer again after that. It is for a command that reads and writes nothing, so
its readings may be composed freely of the other commands'.

**Two writes of one `Gh` are a second apart**, as the same page asks of a
program that makes many (`PAUSE`).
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
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import quote

from kluster import conventions
from kluster.scripts import alert

log = logging.getLogger(__name__)

#: The ledger: the private repository whose issues are the work (dispatch.md §4).
LEDGER = 'Aetf/kluster-ops'
#: The repository whose pull requests do the work.
CODE = 'Aetf/kluster'
#: The branch every pull request here merges into, whose protection names the required checks.
MAIN = 'main'
#: The state of a pull request that merged.
MERGED = 'MERGED'
#: The label that is the queue at `MAIN` (dispatch.md §2.1).
QUEUE = conventions.forge.MERGE_READY.name
#: The account a workflow of `CODE` commits as, whoever's token pushes (ci.md §3).
ACTIONS = 'github-actions[bot]'
#: The account GitHub commits as where it writes a commit itself, for an App or in its UI; its author is who asked.
GITHUB = 'web-flow'
#: The workflow that is the deploy chain (ci.md §3).
CHAIN = 'deploy'
#: The line the body of the alert issue holds that a failed run of the chain opens.
_CHAIN_ALERT = alert.marker(f'{conventions.forge.DEPLOYMENT.name}/{CHAIN}')
#: The deployment repository's Environments that require a reviewer's approval (ci.md §3).
_GATED_ENVIRONMENTS = frozenset(env.name for env in conventions.forge.DEPLOYMENT.environments if env.gated)

#: How long any one `gh` invocation may take. Each is one request, so a slow
#: one is a broken one rather than a big one.
TIMEOUT = 120

#: How many entries a page of a listing holds, the most GitHub gives.
PAGE = 100

#: The most characters GitHub takes as the body of an issue or a comment.
BODY = 65536

#: How long after a write the next one is sent, in seconds.
PAUSE = 1

#: How long an answer no read has asked for is kept, in seconds.
KEPT = 24 * 60 * 60


class ForgeError(RuntimeError):
    """A call to the forge failed, or answered in a shape this module does not read."""


class Gone(ForgeError):
    """What was asked for is not there, or is there no longer: asked again, the forge answers the same."""


#: How `gh` ends its line on such an answer.
_GONE = ('(HTTP 404)', '(HTTP 410)')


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
    body: str = ''
    #: The repository it is of: a "blocked by" link may name an issue of another.
    repository: str = LEDGER
    #: How many comments it holds.
    comments: int = 0

    def __str__(self) -> str:
        return f'{self.repository}#{self.number} ({self.title})'

    @property
    def deploy_alert(self) -> bool:
        """Whether it is the alert issue of the deploy chain, which a failed run of that opens (ci.md §3.4)."""
        return conventions.forge.ALERT.name in self.labels and _CHAIN_ALERT in self.body.splitlines()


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
class Posted(Comment):
    """A comment with its place: the issue or pull request it stands on, and where it falls among a repository's."""

    #: Greater than that of every comment written before it.
    id: int
    #: When it was written, to the second.
    at: datetime
    #: The login of the account that wrote it.
    author: str
    repository: str
    number: int
    #: Whether what it stands on is a pull request.
    on_pull: bool
    url: str


@dataclass(frozen=True)
class Relabeled:
    """A label going on or off an issue of the ledger."""

    #: Greater than that of every change before it.
    id: int
    #: When it was, to the second.
    at: datetime
    number: int
    label: str
    #: Whether it went on.
    on: bool


@dataclass(frozen=True)
class Pull:
    """An open pull request of the code repository."""

    number: int
    body: str
    #: Every path the pull request changes.
    files: frozenset[str]
    #: Whether a bot account opened it, which no session can be (dispatch.md §1).
    by_bot: bool
    #: Whether the pull request carries `QUEUE`.
    queued: bool = field(default=False, kw_only=True)
    #: The head branch the pull request is opened from.
    branch: str = field(default='', kw_only=True)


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
    #: The full SHA of the last commit it put there once merged: its head where the branch was fast-forwarded over it,
    #: and one the forge wrote anew where the forge rebased it.
    landed: str = ''
    #: Whether the account `gh` runs as opened it, which every session of the ledger does.
    mine: bool = True
    #: The login of the account that opened it.
    author: str = ''
    #: Whether the pull request carries `QUEUE`.
    queued: bool = field(default=False, kw_only=True)

    @property
    def url(self) -> str:
        return f'https://github.com/{CODE}/pull/{self.number}'

    @property
    def by_renovate(self) -> bool:
        return self.author == conventions.forge.RENOVATE


@dataclass(frozen=True)
class Merge:
    """A pull request of the code repository that has merged, as a listing has it."""

    number: int
    body: str
    branch: str
    #: The full SHA of its head as it merged.
    head: str
    #: The full SHA of the commit it landed as (`PullRequest.landed`).
    landed: str
    by_renovate: bool


@dataclass(frozen=True)
class Update:
    """A branch moving from one commit to another, by their full SHAs."""

    before: str
    after: str
    at: datetime
    #: Whether the account `gh` runs as moved it.
    mine: bool


class Bucket(enum.StrEnum):
    """What a check has come to."""

    PASS = 'pass'
    FAIL = 'fail'
    PENDING = 'pending'
    SKIPPING = 'skipping'
    CANCEL = 'cancel'


#: The query of the page a `Link` header names as the next.
_NEXT = re.compile(r'\?([^>]*)>; rel="next"')

#: What a run that is over came to, by its conclusion; any other is a failure.
_CONCLUDED = {
    'success': Bucket.PASS,
    'neutral': Bucket.SKIPPING,
    'skipped': Bucket.SKIPPING,
    'cancelled': Bucket.CANCEL,
}


@dataclass(frozen=True)
class Run:
    """A run of a workflow on a pull request."""

    id: int
    name: str
    #: `PENDING` until it has ended.
    bucket: Bucket
    #: When it started; for one run again, the last time.
    started: datetime


@dataclass(frozen=True)
class Deploy:
    """A run of the deploy chain on `MAIN`."""

    id: int
    #: The full SHA of the commit it deploys.
    head: str
    #: `PENDING` until it has ended; `CANCEL` also where a newer push replaced it before its turn.
    bucket: Bucket
    #: When it was made; for one run again, the last time.
    started: datetime
    #: Whether it waits for the approval of `physical` (ci.md §3).
    approval: bool = False

    @property
    def url(self) -> str:
        return f'https://github.com/{CODE}/actions/runs/{self.id}'


@dataclass(frozen=True)
class Check:
    """A check of a pull request, as reported at its head."""

    name: str
    bucket: Bucket
    #: The page of the run that reports it, where the forge names one.
    link: str = ''
    #: The name of the workflow that run is of.
    workflow: str = ''


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Wait:
    """How a landing waits on the forge: the bounds, in seconds, and the pause between two readings."""

    #: For the forge to report what it was sent, and for it to answer again once its answers fail.
    head: float = 5 * 60
    #: For the required checks, several times over what a run of them takes.
    checks: float = 60 * 60
    poll: float = 20
    sleep: Callable[[float], None] = field(default=time.sleep)
    #: The time, which is held against the times the forge gives.
    now: Callable[[], datetime] = field(default=_now)

    @property
    def round(self) -> float:
        """How long the checks of a head may take, from its push to the last of them."""
        return self.head + self.checks


class Issues(Protocol):
    """The issues of the ledger, as a reader of its dispatches asks for them."""

    def issue(self, number: int) -> Issue: ...

    def issues(self, *, label: str | None = None, closed: bool = False) -> list[Issue]:
        """The open issues, narrowed to a label; with `closed`, the closed ones too."""
        ...

    def comments(self, number: int) -> list[Comment]:
        """An issue's comments, oldest first."""
        ...


class Forge(Issues, Protocol):
    """The operations the subcommands make. Issue numbers are the ledger's."""

    def milestones(self) -> list[Milestone]:
        """Every milestone, open and closed."""
        ...

    def thread(self, number: int) -> list[Posted]:
        """An issue's comments, each with its place, in the order they were written."""
        ...

    def comment(self, number: int, body: str) -> None: ...

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None: ...

    def reopen(self, number: int, comment: str) -> None:
        """Reopen a closed issue, once `comment` stands on it, which a call that stopped before may have posted."""
        ...

    def create(self, *, title: str, body: str, labels: Sequence[str], milestone: str | None = None) -> str:
        """File an issue, on an open milestone or on none; its URL."""
        ...

    def blockers(self, number: int) -> list[Issue]:
        """The issues that block issue `number` by the forge's "blocked by" link, open and closed, of any repository."""
        ...

    def link(self, blocker: int, blocked: int) -> None:
        """Have issue `blocker` block issue `blocked`, by that link."""
        ...

    def pulls(self) -> list[Pull]:
        """The code repository's open pull requests."""
        ...


class PullForge(Forge, Protocol):
    """The forge, with the pull request read whole."""

    def pull_request(self, number: int) -> PullRequest: ...

    def updates(self, branch: str = MAIN) -> list[Update]:
        """The latest moves of `branch`, the latest first, as many as one listing holds; none of a branch never pushed."""
        ...

    def queued(self) -> list[int]:
        """The pull requests that carry `QUEUE`, open or not, in the order in which the label went on."""
        ...

    def queued_since(self, number: int) -> datetime | None:
        """When `QUEUE` last went on pull request `number`; None where the forge does not list that."""
        ...

    def opened_from(self, branch: str) -> list[int]:
        """The pull requests opened from `branch` of the code repository, open or not, the latest first."""
        ...

    def described(self) -> list[tuple[int, str]]:
        """Each open pull request, with its description, in one listing."""
        ...

    def merges(self) -> list[Merge]:
        """The latest pull requests to merge into `MAIN`, as many as one listing holds."""
        ...


def said(forge: Forge, number: int, opening: str) -> bool:
    """Whether a comment of the account's own on issue `number` has a paragraph that opens with `opening`."""
    return any(c.mine and f'\n\n{opening}' in f'\n\n{c.body}' for c in forge.comments(number))


def _bucket(raw: dict[str, Any]) -> Bucket:
    """What a check run or a workflow run has come to."""
    return _CONCLUDED.get(str(raw['conclusion']), Bucket.FAIL) if raw['status'] == 'completed' else Bucket.PENDING


def _issue(raw: dict[str, Any]) -> Issue:
    milestone = cast(dict[str, Any] | None, raw.get('milestone'))
    return Issue(
        number=int(raw['number']),
        title=str(raw['title']),
        open=str(raw['state']).upper() == 'OPEN',
        labels=frozenset(str(label['name']) for label in cast(list[dict[str, Any]], raw['labels'])),
        milestone=str(milestone['title']) if milestone else None,
        body=str(raw.get('body') or '').replace('\r\n', '\n'),
        repository=str(raw['repository_url']).rpartition('/repos/')[2],
        comments=int(raw['comments']),
    )


def _since(moment: datetime) -> str:
    """`moment` as the API takes it."""
    return moment.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def _answers() -> Path:
    """Where this user's reads keep their answers on this machine: under the XDG cache directory."""
    return Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'kluster' / 'forge'


@dataclass(frozen=True)
class Gh:
    """The forge through the `gh` on `PATH`, which `mise x` makes the pinned one."""

    #: The directory the answers are kept in. Every session of a user shares
    #: it, and what is in it may be deleted at any time.
    answers: Path = field(default_factory=_answers)
    #: The clock the pause between two writes is taken on.
    wait: Wait = field(default_factory=Wait)
    #: Whether a read is asked of GitHub once, and answered from memory after that.
    once: bool = False
    #: What each read gave, with `once`.
    _given: dict[str, tuple[Any, str]] = field(default_factory=dict[str, tuple[Any, str]], init=False, repr=False)
    #: When it last wrote; empty until it has.
    _wrote: list[datetime] = field(default_factory=list[datetime], init=False, repr=False)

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
            refusal = f'`gh {" ".join(args)}` failed: {detail[-1] if detail else completed.returncode}'
            raise (Gone if refusal.endswith(_GONE) else ForgeError)(refusal)
        return completed.stdout

    def _json(self, args: Sequence[str]) -> Any:
        out = self._run(args)
        try:
            return json.loads(out)
        except json.JSONDecodeError as exc:
            raise ForgeError(f'`gh {" ".join(args)}` printed no JSON: {exc}') from exc

    def _read(self, path: str) -> tuple[Any, str]:
        """What GitHub answers at `path`, and the query of the page it named as the next when it gave that answer."""
        if not self.once:
            return self._ask(path)
        if path not in self._given:
            self._given[path] = self._ask(path)
        return self._given[path]

    def _ask(self, path: str) -> tuple[Any, str]:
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
        """Every entry of the listing at `path`, whose answer holds them itself or under the key `under`."""
        return [entry for page in self._each_page(path, under) for entry in page]

    def _each_page(self, path: str, under: str | None = None) -> Iterator[list[dict[str, Any]]]:
        """The pages of that listing, each read as it is asked for.

        Each page is a read of its own, and names the next. For the issues
        that is a place in the listing and no count, so an entry that leaves
        between two reads hides no other. A page that has not changed says
        nothing of one that came after it since, so a full one that named none
        is followed by the next all the same.
        """
        first = f'{path}{"&" if "?" in path else "?"}per_page={PAGE}'
        page, pages = first, 1
        while True:
            answer, after = self._read(page)
            listed = cast(list[dict[str, Any]], answer if under is None else answer[under])
            yield listed
            pages += 1
            if after:
                page = f'{path.partition("?")[0]}?{after}'
            elif len(listed) >= PAGE:
                page = f'{first}&page={pages}'
            else:
                return

    def _send(self, method: str, path: str, payload: Mapping[str, object] | None = None) -> str:
        """One write, its `payload` the request's JSON body, and what GitHub answers."""
        for last in self._wrote:
            if (left := PAUSE - (self.wait.now() - last).total_seconds()) > 0:
                self.wait.sleep(min(left, PAUSE))  # the time of day may have been set back since
        self._wrote[:] = [self.wait.now()]
        if payload is None:
            return self._run(['api', '-X', method, path])
        return self._run(['api', '-X', method, path, '--input', '-'], stdin=json.dumps(payload))

    @cached_property
    def _login(self) -> str:
        """The account `gh` runs as."""
        return str(self._get('user')['login'])

    def issue(self, number: int) -> Issue:
        return _issue(self._get(f'repos/{LEDGER}/issues/{number}'))

    def issues(self, *, label: str | None = None, closed: bool = False) -> list[Issue]:
        # GitHub lists pull requests among the issues.
        listed = (
            self._pages(f'repos/{LEDGER}/issues?state={"all" if closed else "open"}')
            if label is None
            else self._labeled(LEDGER, label, closed=closed)
        )
        return [_issue(raw) for raw in listed if 'pull_request' not in raw]

    def _labeled(self, repository: str, label: str, *, closed: bool) -> list[dict[str, Any]]:
        """The open issues and pull requests of `repository` that carry `label`; with `closed`, the closed ones too.

        GitHub's listing by label holds a change of one only some seconds
        after it was made. The repository's events have it within about a
        second, each with the issue as it now is, so whatever the latest page
        of them is about is read there.
        """
        state = 'all' if closed else 'open'
        listed = self._pages(f'repos/{repository}/issues?state={state}&labels={quote(label, safe="")}')
        carrying = {int(raw['number']): raw for raw in listed}
        for event in self._get(f'repos/{repository}/issues/events?per_page={PAGE}'):
            raw = event['issue']
            if raw is None:  # it was deleted since
                continue
            if (closed or raw['state'] == 'open') and any(on['name'] == label for on in raw['labels']):
                carrying[int(raw['number'])] = raw
            else:
                _ = carrying.pop(int(raw['number']), None)
        return list(carrying.values())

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
        _ = self.tell(LEDGER, number, body)

    def tell(self, repository: str, number: int, body: str) -> str:
        """Comment on an issue or a pull request of `repository`; the comment's URL."""
        return str(
            json.loads(self._send('POST', f'repos/{repository}/issues/{number}/comments', {'body': body}))['html_url']
        )

    def posted(self, repository: str, since: datetime) -> list[Posted]:
        # GitHub narrows this listing by when a comment was last edited, `since` itself included.
        return self._posted(repository, f'issues/comments?since={_since(since)}')

    def thread(self, number: int) -> list[Posted]:
        return self._posted(LEDGER, f'issues/{number}/comments')

    def _posted(self, repository: str, listing: str) -> list[Posted]:
        """The comments of a listing of `repository`, by id."""
        # An edit between two pages can put a comment on both.
        listed = {int(raw['id']): raw for raw in self._pages(f'repos/{repository}/{listing}')}
        return [
            Posted(
                body=str(raw['body']),
                mine=raw['user']['login'] == self._login,
                id=id_,
                at=datetime.fromisoformat(raw['created_at']),
                author=str(raw['user']['login']),
                repository=repository,
                number=int(str(raw['issue_url']).rpartition('/')[2]),
                on_pull='/pull/' in str(raw['html_url']),
                url=str(raw['html_url']),
            )
            for id_, raw in sorted(listed.items())
        ]

    def relabeled(self, since: datetime) -> list[Relabeled]:
        # The listing takes no time to begin at, and has the latest event first.
        # One that comes between two pages puts the last of the first on the second as well.
        events: dict[int, dict[str, Any]] = {}
        for page in self._each_page(f'repos/{LEDGER}/issues/events'):
            events |= {int(raw['id']): raw for raw in page}
            if page and datetime.fromisoformat(page[-1]['created_at']) < since:
                break
        return [
            Relabeled(
                id=id_,
                at=datetime.fromisoformat(raw['created_at']),
                number=int(raw['issue']['number']),
                label=str(raw['label']['name']),
                on=raw['event'] == 'labeled',
            )
            for id_, raw in sorted(events.items())
            if raw['event'] in ('labeled', 'unlabeled')
            and raw['issue'] is not None  # an issue that was deleted since
            and datetime.fromisoformat(raw['created_at']) >= since
        ]

    def relabel(self, number: int, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        labels = f'repos/{LEDGER}/issues/{number}/labels'
        if add:
            _ = self._send('POST', labels, {'labels': list(add)})
        for label in remove:
            _ = self._send('DELETE', f'{labels}/{quote(label, safe="")}')

    def create(self, *, title: str, body: str, labels: Sequence[str], milestone: str | None = None) -> str:
        # GitHub makes a label an issue names that the repository lacks, so a misspelled one is refused here.
        unknown = sorted(set(labels) - self._labels(LEDGER))
        if unknown:
            raise ForgeError(f'{LEDGER} has no label {", ".join(unknown)}')
        issue: dict[str, object] = {'title': title, 'body': body, 'labels': list(labels)}
        if milestone is not None:
            listed = self._pages(f'repos/{LEDGER}/milestones?state=open')
            issue['milestone'] = next((raw['number'] for raw in listed if raw['title'] == milestone), None)
            if issue['milestone'] is None:
                raise ForgeError(f'{LEDGER} has no open milestone {milestone!r}')
        return str(json.loads(self._send('POST', f'repos/{LEDGER}/issues', issue))['html_url'])

    def blockers(self, number: int) -> list[Issue]:
        return [_issue(raw) for raw in self._pages(f'repos/{LEDGER}/issues/{number}/dependencies/blocked_by')]

    def link(self, blocker: int, blocked: int) -> None:
        # GitHub names the one that blocks by its id, which is not its number.
        id_ = self._get(f'repos/{LEDGER}/issues/{blocker}')['id']
        _ = self._send('POST', f'repos/{LEDGER}/issues/{blocked}/dependencies/blocked_by', {'issue_id': id_})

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
                queued=any(label['name'] == QUEUE for label in cast(list[dict[str, Any]], raw.get('labels', []))),
                branch=str(raw['head']['ref']),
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
            landed=str(raw['merge_commit_sha'] or ''),
            mine=raw['user']['login'] == self._login,
            author=str(raw['user']['login']),
            queued=any(label['name'] == QUEUE for label in cast(list[dict[str, Any]], raw.get('labels', []))),
        )

    def open_pull(self, *, head: str, title: str, body: str, base: str = MAIN) -> str:
        """Open a pull request of the code repository over REST; its URL."""
        raw = self._send('POST', f'repos/{CODE}/pulls', {'head': head, 'base': base, 'title': title, 'body': body})
        return str(json.loads(raw)['html_url'])

    def edit_pull(self, number: int, *, title: str | None = None, body: str | None = None) -> str:
        """Update a pull request of the code repository over REST with the provided fields; its URL."""
        payload: dict[str, object] = {}
        if title is not None:
            payload['title'] = title
        if body is not None:
            payload['body'] = body
        raw = self._send('PATCH', f'repos/{CODE}/pulls/{number}', payload)
        return str(json.loads(raw)['html_url'])

    def accounts(self, commit: str) -> tuple[str, str]:
        # The answer holds the commit's changes a page of files at a time, and nothing here reads one.
        raw = self._get(f'repos/{CODE}/commits/{commit}?per_page=1')
        author, committer = (str(raw[role]['login']) if raw[role] else '' for role in ('author', 'committer'))
        return author, committer

    def discussed(self, since: datetime) -> list[tuple[int, str]]:
        # The endpoint lists the comments of issues and pull requests alike, and only the page's URL tells them apart.
        return [
            (int(str(raw['issue_url']).rsplit('/', 1)[1]), str(raw['body']))
            for raw in self._pages(f'repos/{CODE}/issues/comments?since={_since(since)}')
            if '/pull/' in str(raw['html_url'])
        ]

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
            latest[name, workflow, event] = Check(
                name, _bucket(raw), link=str(raw['details_url'] or ''), workflow=workflow
            )
        return list(latest.values())

    def queued(self) -> list[int]:
        def went_on(number: int) -> tuple[bool, str, int]:
            last = self._last_queued(number)
            # One whose event is not listed yet went on last. The forge's times sort as text.
            return (False, *last) if last is not None else (True, '', number)

        labeled = self._labeled(CODE, QUEUE, closed=True)
        return sorted((int(raw['number']) for raw in labeled if 'pull_request' in raw), key=went_on)

    def queued_since(self, number: int) -> datetime | None:
        last = self._last_queued(number)
        return datetime.fromisoformat(last[0]) if last is not None else None

    def _last_queued(self, number: int) -> tuple[str, int] | None:
        """The last event of `QUEUE` going on pull request `number`, by its time and its id; None while none is listed."""
        events = [
            (str(raw['created_at']), int(raw['id']))
            for raw in self._pages(f'repos/{CODE}/issues/{number}/events')
            if raw['event'] == 'labeled' and raw['label']['name'] == QUEUE
        ]
        return max(events, default=None)

    def opened_from(self, branch: str) -> list[int]:
        # GitHub lists the latest first, and passes over a head that names no owner.
        head = quote(f'{CODE.partition("/")[0]}:{branch}', safe='')
        return [int(raw['number']) for raw in self._pages(f'repos/{CODE}/pulls?state=all&head={head}')]

    def described(self) -> list[tuple[int, str]]:
        return [(int(raw['number']), str(raw['body'] or '')) for raw in self._pages(f'repos/{CODE}/pulls?state=open')]

    def label_pull(self, number: int, label: str) -> None:
        _ = self._send('POST', f'repos/{CODE}/issues/{number}/labels', {'labels': [label]})

    def unlabel_pull(self, number: int, label: str) -> None:
        _ = self._send('DELETE', f'repos/{CODE}/issues/{number}/labels/{quote(label, safe="")}')

    def main(self) -> str:
        return str(self._get(f'repos/{CODE}/git/ref/heads/{MAIN}')['object']['sha'])

    def fast_forward(self, commit: str) -> None:
        _ = self._send('PATCH', f'repos/{CODE}/git/refs/heads/{MAIN}', {'sha': commit, 'force': False})

    def updates(self, branch: str = MAIN) -> list[Update]:
        ref = quote(f'refs/heads/{branch}', safe='/')
        raw = cast(list[dict[str, Any]], self._get(f'repos/{CODE}/activity?ref={ref}&per_page={PAGE}'))
        return [
            Update(
                before=str(update['before']),
                after=str(update['after']),
                at=datetime.fromisoformat(update['timestamp']),
                mine=update['actor']['login'] == self._login,
            )
            for update in raw
        ]

    def runs(self, head: str) -> list[Run]:
        return [
            Run(
                id=int(raw['id']),
                name=str(raw['name']),
                bucket=_bucket(raw),
                started=datetime.fromisoformat(raw['run_started_at']),
            )
            for raw in self._pages(f'repos/{CODE}/actions/runs?head_sha={head}', under='workflow_runs')
            if raw['event'] == 'pull_request'
        ]

    def _awaiting_approval(self, run: int) -> bool:
        """Whether workflow run `run` has a pending deployment awaiting a reviewer of a gated Environment.

        GitHub also reports `status == 'waiting'` while a job enters an ungated
        Environment or waits on a job-level concurrency group, where
        `pending_deployments` holds no gated reviewer entry (or is empty).
        """
        pending = cast(list[dict[str, Any]], self._get(f'repos/{CODE}/actions/runs/{run}/pending_deployments'))
        return any(
            str(entry['environment']['name']) in _GATED_ENVIRONMENTS and bool(entry['reviewers']) for entry in pending
        )

    def chain_runs(self) -> list[Deploy]:
        listed = self._get(f'repos/{CODE}/actions/workflows/{CHAIN}.yml/runs?branch={MAIN}&per_page={PAGE}')
        return [
            Deploy(
                id=int(raw['id']),
                head=str(raw['head_sha']),
                bucket=_bucket(raw),
                started=datetime.fromisoformat(raw['run_started_at']),
                approval=raw['status'] == 'waiting' and self._awaiting_approval(int(raw['id'])),
            )
            for raw in cast(list[dict[str, Any]], listed['workflow_runs'])
        ]

    def merges(self) -> list[Merge]:
        listed = self._get(f'repos/{CODE}/pulls?state=closed&base={MAIN}&sort=updated&direction=desc&per_page={PAGE}')
        return [
            Merge(
                number=int(raw['number']),
                body=str(raw['body'] or ''),
                branch=str(raw['head']['ref']),
                head=str(raw['head']['sha']),
                landed=str(raw['merge_commit_sha']),
                by_renovate=raw['user']['login'] == conventions.forge.RENOVATE,
            )
            for raw in cast(list[dict[str, Any]], listed)
            if raw['merged_at'] is not None
        ]

    def cancel(self, run: int) -> None:
        _ = self._send('POST', f'repos/{CODE}/actions/runs/{run}/cancel')

    def rerun(self, run: int) -> None:
        _ = self._send('POST', f'repos/{CODE}/actions/runs/{run}/rerun')

    def close(self, number: int, comment: str) -> None:
        if not said(self, number, comment):
            self.comment(number, comment)
        _ = self._send('PATCH', f'repos/{LEDGER}/issues/{number}', {'state': 'closed', 'state_reason': 'completed'})

    def reopen(self, number: int, comment: str) -> None:
        if not said(self, number, comment):
            self.comment(number, comment)
        _ = self._send('PATCH', f'repos/{LEDGER}/issues/{number}', {'state': 'open'})
