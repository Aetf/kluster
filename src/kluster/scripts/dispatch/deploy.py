"""The deploy chain, as a landing reads it: its alert issue, whether it is at rest, and the deploy that carries a commit.

A move of `main` starts a run of the chain (ci.md §3). One runs at a time, and
of those that wait for their turn a newer one replaces the older, whose commit
it carries. So a commit is deployed by any run whose head holds it, and a run
that was cancelled says nothing.

**The chain raises its alert issue by itself**, and nothing in the chain closes
it. `Chain.alert` does, once the run of the newest commit and the last run to
start have succeeded: they are two where an older run was run again, and either
says what is deployed. While one is under way the issue stands, since that run
may be raising it again, and so it does after one that was stopped by hand,
whose jobs may have failed or been cut off.

**A run that waits at the approval of `physical` waits for the operator**, so
no wait here outlasts one: it ends in `Stopped`, once the ledger asks for the
approval (`Chain.asks`). What that writes stands once for each run.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from itertools import takewhile
from typing import Protocol

from . import ledger, ready
from .forge import CODE, MAIN, Bucket, Deploy, Forge, ForgeError, Gone, Issue, Wait, said
from .merge import MergeForge, Repository
from .prcheck import PullUnreadable, dispatched
from .ready import Word
from .record import RecordUnreadable

log = logging.getLogger(__name__)

#: The label of an issue that waits for a step only the operator can take.
OPERATOR = ledger.OPERATOR

#: What a concluded deploy run is called in the landing's log, by its bucket.
_OUTCOME = {
    Bucket.PASS: 'succeeded',
    Bucket.FAIL: 'failed',
    Bucket.SKIPPING: 'skipped',
}


class Stopped(Exception):
    """A landing ended with something undone: in the queue, in a close-out, or in the deploy that it waited for."""


class RunsForge(Forge, Protocol):
    """The forge, with the runs of the deploy chain."""

    def chain_runs(self) -> list[Deploy]:
        """The latest runs of the deploy chain on `forge.MAIN`, as many as one listing holds."""
        ...


class ChainForge(MergeForge, RunsForge, Protocol):
    """The forge, with what following a deploy takes."""


def alerts(forge: Forge) -> list[Issue]:
    """The open alert issues of the chain, the oldest first."""
    return sorted((i for i in forge.issues(label=ledger.ALERT) if i.deploy_alert), key=lambda issue: issue.number)


def recovered(forge: RunsForge) -> Deploy | None:
    """The chain's newest run, where that and the last to start have both succeeded, so that no alert issue holds."""
    runs = forge.chain_runs()
    if not runs:
        return None
    newest, last = max(runs, key=lambda run: run.id), max(runs, key=lambda run: (run.started, run.id))
    return newest if newest.bucket is Bucket.PASS and last.bucket is Bucket.PASS else None


def at_approval(forge: RunsForge) -> Deploy | None:
    """The run that waits at the approval of `physical`."""
    return next((run for run in forge.chain_runs() if run.approval), None)


@dataclass
class Chain:
    """The deploy chain."""

    forge: ChainForge
    repository: Repository
    wait: Wait
    #: Whether each commit asked about holds each other, which does not change.
    _held: dict[tuple[str, str], bool] = field(default_factory=dict[tuple[str, str], bool])
    #: The issue filed here for each opening, which the forge's listing may not hold yet.
    _filed: dict[str, int] = field(default_factory=dict[str, int])
    #: The runs observed in `PENDING` during `follow` or `rest`.
    _watching: set[int] = field(default_factory=set[int])
    #: The runs whose completion has already been logged.
    _logged: set[int] = field(default_factory=set[int])
    #: Commits moved onto `main` whose deploys have not yet been logged.
    _expected: list[str] = field(default_factory=list[str])

    def expect(self, commit: str) -> None:
        """Track `commit` so the deploy carrying it is logged when it ends."""
        self._expected.append(commit)

    def alert(self) -> Issue | None:
        """The chain's open alert issue, until its newest run and the last to start have succeeded; closed then.

        One that a dispatch is live on stays open under it, and holds nothing.
        """
        raised = alerts(self.forge)
        if not raised:
            return None
        newest = recovered(self.forge)
        if newest is None:
            return raised[-1]
        for issue in raised:
            if not ledger.claimed(issue):
                log.info('closing #%d, the alert of a failed deploy: %s succeeded since', issue.number, newest.url)
                self.forge.close(issue.number, f'Closed by `dispatch land`: {newest.url} succeeded since.')
        return None

    def busy(self) -> bool:
        """Whether a run is under way or waits for its turn: a newer one that is made now could replace what waits."""
        return any(run.bucket is Bucket.PENDING for run in self.forge.chain_runs())

    def rest(self) -> None:
        """Wait until the chain is not `busy`. Raises `Stopped` where a run waits at the approval."""
        log.info(
            'waiting for the deploy chain to end what it runs: a few minutes a run, and more where it has much to write'
        )
        while True:
            runs = self.patient(self._runs)
            self._report(runs)
            if not any(run.bucket is Bucket.PENDING for run in runs):
                return
            self._approved()
            self.wait.sleep(self.wait.poll)

    def follow(self, commit: str | None) -> bool:
        """Wait until the deploy that carries `commit` has ended, or, with none, the run under way; whether it waited.

        Raises `Stopped` where the deploy failed, where a run waits at the
        approval, or where none that carries `commit` is listed within
        `Wait.head`.
        """
        since, waited = self.wait.now(), False
        while True:
            runs = self.patient(self._runs)
            carrying = self._carrying(runs, commit) if commit is not None else runs[:1]
            done = next((run for run in carrying if run.bucket is Bucket.PASS), None)
            if done is not None:
                self._report(runs, also=done if (commit is not None or waited) else None)
                _ = self.patient(self.alert)
                return waited
            pending = any(run.bucket is Bucket.PENDING for run in carrying)
            if commit is None and not (pending or waited):
                self._report(runs)
                return False
            if carrying and not pending:
                self._report(runs, also=carrying[0])
                raise Stopped(self._failed(carrying[0]))
            self._report(runs)
            self._approved()
            if not carrying and self.wait.now() - since >= timedelta(seconds=self.wait.head):
                raise Stopped(
                    f'no run of the deploy chain carries {commit} but what was cancelled, so it is on `{MAIN}` and '
                    f'nobody deploys it: `gh workflow run deploy.yml --repo {CODE} --ref {MAIN}` starts a run, unless '
                    'ci.md §3.3 has the workflow disabled'
                )
            if not waited:
                log.info(
                    'waiting for %s: a few minutes, and more where it has much to write',
                    f'the deploy that carries {commit[:12]}' if commit is not None else f'the deploy {runs[0].url}',
                )
            waited = True
            self.wait.sleep(self.wait.poll)

    def _carried(self, run: Deploy, runs: Sequence[Deploy]) -> list[int]:
        """The merged pull requests `run` carried that no earlier succeeded run deployed, sorted by number."""
        before = max((r for r in runs if r.bucket is Bucket.PASS and r.id < run.id), key=lambda r: r.id, default=None)
        return sorted(
            merge.number
            for merge in self.forge.merges()
            if merge.landed
            and self._holds(run.head, merge.landed)
            and not (before is not None and self._holds(before.head, merge.landed))
        )

    def _report(self, runs: Sequence[Deploy], *, also: Deploy | None = None) -> None:
        """Log each newly concluded run that this chain watched, was handed, or expects, in ascending id order."""
        self._watching.update(r.id for r in runs if r.bucket is Bucket.PENDING)
        for run in sorted(runs, key=lambda r: r.id):
            outcome = _OUTCOME.get(run.bucket)
            if outcome is None or run.id in self._logged:
                continue
            if not (run.id in self._watching or run is also or any(self._holds(run.head, c) for c in self._expected)):
                continue
            carried = self.patient(partial(self._carried, run, runs))
            summary = f'carried {", ".join(f"#{n}" for n in carried)}' if carried else 'no listed pull requests'
            if run.bucket is Bucket.PASS:
                log.info('deploy %s: %s (%s)', outcome, run.url, summary)
            else:
                log.warning('deploy %s: %s (%s)', outcome, run.url, summary)
            self._logged.add(run.id)
            self._expected = [c for c in self._expected if not self._holds(run.head, c)]

    def _runs(self) -> list[Deploy]:
        """The runs that were not cancelled, the last to start first."""
        standing = [run for run in self.forge.chain_runs() if run.bucket is not Bucket.CANCEL]
        return sorted(standing, key=lambda run: (run.started, run.id), reverse=True)

    def _carrying(self, runs: Sequence[Deploy], commit: str) -> list[Deploy]:
        """Those of `runs` whose head holds `commit`, the newest first: `main` only moves forward."""
        newest = sorted(runs, key=lambda run: run.id, reverse=True)
        return list(takewhile(lambda run: self._holds(run.head, commit), newest))

    def _holds(self, commit: str, ancestor: str) -> bool:
        asked = commit, ancestor
        if asked not in self._held:
            for one in asked:
                self.repository.have(one)
            self._held[asked] = self.repository.contains(commit, ancestor)
        return self._held[asked]

    def patient[R](self, read: Callable[[], R]) -> R:
        """What `read` gives, asked again for as long as `Wait.head` while the forge fails it."""
        failing = None
        while True:
            try:
                return read()
            except ForgeError as exc:
                failing = failing or self.wait.now()
                if self.wait.now() - failing >= timedelta(seconds=self.wait.head):
                    raise Stopped(f'{exc}. The deploy goes on, and `dispatch land` waits for it again') from exc
                log.warning('asking the forge again: %s', exc)
                self.wait.sleep(self.wait.poll)

    def _failed(self, run: Deploy) -> str:
        alert = self.patient(self.alert)
        if alert is None:
            return f'the deploy failed, and no alert issue of it is open: {run.url}'
        return (
            f'the deploy failed: {run.url}. Nothing lands but its repair while #{alert.number} is open: '
            f'`dispatch claim {alert.number} <brief>` takes that on, by ci.md §3.4'
        )

    # -- the approval ----------------------------------------------------------

    def _approved(self) -> None:
        """Raise `Stopped` where a run waits at the approval, once the ledger asks for that."""
        waits = self.patient(self.asks)
        if waits is not None:
            raise Stopped(waits)

    def asks(self) -> str | None:
        """What every deploy waits for, once an issue asks the operator for it; None where no run is at the approval."""
        waiting = at_approval(self.forge)
        if waiting is None:
            return None
        asked = ' and '.join(f'#{number}' for number in self._ask(waiting))
        return (
            f"{waiting.url} waits for the approval of `physical`, which is the operator's, and every deploy waits "
            f'behind it. `{OPERATOR}` on {asked} asks for it'
        )

    def _ask(self, run: Deploy) -> list[int]:
        """Have the ledger ask the operator for the approval that `run` waits at; the issues that do.

        They are those of the pull requests it carries whose ready record
        names a step of `physical`. Where none does, that is an issue filed
        here. Serialized on this machine via `Repository.asking` so concurrent
        deploy watchers file and comment once.
        """
        carried = self._carried(run, self._runs())
        opening = f'**The deploy waits for the approval of `physical`**: {run.url}'
        with self.repository.asking() as asked:
            named: list[int] = []
            for number in carried:
                issue, word = self._step(number)
                if issue is None or word is None:
                    continue
                named.append(issue)
                if not said(self.forge, issue, opening):
                    self.forge.comment(issue, _question(opening, number, word))
                if OPERATOR not in self.forge.issue(issue).labels:
                    self.forge.relabel(issue, add=[OPERATOR])
            return named or [self._file(run, opening, carried, asked)]

    def _step(self, number: int) -> tuple[int | None, Word | None]:
        """The open issue of merged pull request `number`, and the word of its ready record where that covers a step."""
        pull = self.forge.pull_request(number)
        try:
            issue = dispatched(self.forge, pull, ended=True).issue
            stands = ready.latest(issue.number, self.forge.comments(issue.number), number)
        except (PullUnreadable, RecordUnreadable) as exc:
            log.info('whether #%d names a step of `physical` does not read: %s', number, exc)
            return None, None
        if not issue.open or stands is None or stands.word is None or stands.word.step is None:
            return None, None
        return issue.number, stands.word

    def _file(self, run: Deploy, opening: str, carried: Collection[int], asked: dict[str, int]) -> int:
        """The open issue that asks for the approval of `run`, filed where there is none."""
        if opening in self._filed:
            return self._filed[opening]
        recorded = asked.get(opening)
        if recorded is not None:
            try:
                issue = self.forge.issue(recorded)
            except Gone as exc:
                log.warning('recorded approval issue #%d is gone: %s', recorded, exc)
                _ = asked.pop(opening, None)
            else:
                if issue.open and opening in issue.body:
                    self._filed[opening] = recorded
                    return recorded
                _ = asked.pop(opening, None)
        filed = next((i for i in self.forge.issues(label=OPERATOR) if opening in i.body), None)
        if filed is not None:
            _ = asked.pop(opening, None)
            asked[opening] = filed.number
            self._filed[opening] = filed.number
            return filed.number
        log.info('filing what asks the operator for the approval')
        pulls = ', '.join(f'{CODE}#{number}' for number in carried) or 'no pull request that merged lately'
        url = self.forge.create(
            title='The deploy waits for the approval of `physical`',
            body=(
                f'{opening}\n\nIt carries {pulls}, and no ready record of these names a resource step of `physical`. '
                f'The plan is the log of its job `plan-physical`.\n\n{_ENDS}'
            ),
            labels=['area/physical', 'kind/ops', OPERATOR],
        )
        number = int(url.rsplit('/', 1)[1])
        _ = asked.pop(opening, None)
        asked[opening] = number
        self._filed[opening] = number
        return number


#: What closes each question, after what the plan is.
_ENDS = (
    "The approval is the operator's to give, on the run's page: no session gives it.\n\n"
    f'Once the deploy has ended, `{OPERATOR}` comes off, and the issue is closed if nothing else is left of it.'
)


def _question(opening: str, number: int, word: Word) -> str:
    """The comment that asks for an approval the operator gave a word on before the pull request landed."""
    quoted = '\n'.join(f'> {line}' for line in word.quote.splitlines())
    return (
        f'{opening}\n\nIt carries {CODE}#{number}. What a preview showed before that landed: {word.step}\n\n'
        f"The operator's word on it:\n\n{quoted}\n\nThe plan is the log of the run's job `plan-physical`, and the word "
        f'covers it where it shows this and no more.\n\n{_ENDS}'
    )
