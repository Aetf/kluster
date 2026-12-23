"""`dispatch merge`: a pull request lands through the dispatch that owns it, and the dispatch ends with it.

`check` reads the forge and returns every precondition the merge fails, so a
refused merge reports all of them at once and has changed nothing: the pull
request belongs to a live builder dispatch this session holds; its title
leads with the record's RFC slice; its description holds the form of
dispatch.md §1.1 for the record's `closes`; no issue the merge closes
carries a live dispatch the merge does not end, or records that do not read;
a review dispatched for the pull request
left a comment naming the head the builder reported; and the forge's head is
that reported head, or the dispatcher's own rebase of it (§2 rule 8),
compared before anything rewrites the branch. A branch stacked on a pull
request that merged is compared, and rebased, by its own commits alone,
which `_stacked` finds.

`merge` then takes the merge's turn at `main` (`turn`), where the repository
has the label for one, and until the turn is its own touches nothing of its
branch. It runs `check` again once it is, since a review, a head or a claim
can move in that wait, and a refusal there leaves the branch as it was.

It lands the pull request as §2 rule 4 and github.md §3 have it, at most
`ATTEMPTS` times while `main` moves under it: fetch, compare again, rebase
onto the forge's `main`, push, wait for the required checks and then for the
stack previews at the pushed head, read again what is live on the issues the
merge closes, merge with the pushed head as the one the forge must still
hold. `jj git push` refuses a branch the forge moved since the fetch, so the
push replaces only the head the comparison read. A conflict, a red required
check, a merge state other than `main` moving, or a wait that runs out stops
it with nothing merged, and so does a stack preview that failed or was
cancelled, unless the operator's word names it (`Word`), which the `end`
record then quotes beside each preview it went past, and a dispatch claimed
while it waited that the merge would close an issue under. A stop after the
push leaves the forge's head as the dispatcher's own rebase, which a second
run takes up. Once merged it reads the records again, since a dispatch may be
claimed as it merges, and ends the pull request's dispatches, which are every
dispatch on its branch and each on its issue whose `pr` it is, and nothing
else on the issue: each issue the merge closes and left open closed, unless a
live dispatch the merge does not end stands on it or its records do not read,
or, where the record leaves its issue open, a comment saying what remains; an
`end` record naming those dispatches; the claim label off once the records,
read again right before, leave no dispatch on the issue live, and, on that
reading, each closed issue such a dispatch or such records stand on reopened;
and each workspace those dispatches name,
and no live one does, forgotten and removed, and the directory each keeps off
its checkout (`products`), the workspace gone already or not. Each of those
steps is skipped where it is done already, so a close-out that stopped part
way is finished by running `merge` again.

The waits are bounded (`Wait`), and a wait that runs out is a stop-loss,
never a verdict on the checks.
"""

from __future__ import annotations

import logging
import re
import shlex
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from . import hooks, ledger, prbody, products, record, turn
from .brief import FrontMatter, Role
from .claim import Precondition, Refusal, Refused, refuse_blank_word
from .forge import Bucket, Check, ForgeError, Landing, PullForge, PullRequest, Wait, run_local
from .gates.tags import AT
from .prcheck import Dispatched, PullUnreadable, dispatched
from .record import Event, Record, RecordUnreadable, Waiver

log = logging.getLogger(__name__)

#: How many times `merge` goes round while `main` moves under the pull request.
ATTEMPTS = 3

#: A full commit SHA.
FULL_SHA = re.compile(r'[0-9a-f]{40}')
#: The fewest leading characters of a head a review may name it by.
SHORT_SHA = 12
#: A review comment's first line (dispatch.md §3): a heading whose text is `Review` and then `(`, `:` or a dash, or
#: the end of the line, as `## Review (round 2)`, `## Review: style` or `## Review — head …`; `## Review answers`
#: is none. `harvest` reads a review by it too.
REVIEW_HEADING = re.compile(r'\A#{1,6}[ \t]+Review[ \t]*(?:[(:\-–—]|$)', re.M)
#: A commit a comment names, by twelve characters or more.
_SHA = re.compile(r'(?<![0-9a-f])[0-9a-f]{12,40}(?![0-9a-f])')
#: What the comment on an issue left open says before what remains.
REMAINS = 'What remains:'

#: The name of a stack preview's check: preview.yml's `preview` job, a matrix
#: over the stacks a change touches, reports `preview (<stack>)` for each, or
#: `preview` alone where no stack is touched and the job is skipped whole.
PREVIEW = re.compile(r'preview(?: \(.+\))?')
#: Where the forge puts a check that did not pass: failed, or cancelled.
RED = frozenset({Bucket.FAIL, Bucket.CANCEL})

#: The merge states the forge reports once it has worked one out.
BEHIND = 'BEHIND'
BLOCKED = 'BLOCKED'
UNKNOWN = 'UNKNOWN'
MERGED = 'MERGED'


class Stopped(Exception):
    """The merge stopped part way: before the merge with nothing merged, or in the close-out after it."""


class StackUntold(Exception):
    """Nothing says where a stacked branch's own commits begin, though a review names a merged pull request's head in it.

    The branch's head is then refused: by `check`, or after it (`_refused_late`).
    """


class PastRefused(ValueError):
    """Previews named to go past with no operator's word to license them; nothing was read or changed."""


@dataclass(frozen=True)
class Word:
    """The operator's word, quoted whole, and the stack previews it licenses a merge past, by their check names.

    A red preview it does not name stops the merge as it would with no word.
    """

    quote: str
    past: frozenset[str]

    def flags(self) -> str:
        """The word as `dispatch merge` takes it on its command line."""
        return ' '.join(
            [f'--operator-word {shlex.quote(self.quote)}', *(f'--past {shlex.quote(p)}' for p in sorted(self.past))]
        )


def _licensed(red: list[Check], word: Word | None) -> tuple[list[Check], list[Check]]:
    """`red` split into the previews `word` names, which it licenses, and the rest."""
    past = word.past if word is not None else frozenset[str]()
    return [c for c in red if c.name in past], [c for c in red if c.name not in past]


#: How a stop on a red preview no word names says the way through.
_WAY = (
    'A preview red for an outside reason, such as a provider outage or a missing credential, goes past only on the '
    "operator's word naming it, `--operator-word '<quote>' --past '<check>'` for each, which the end record quotes"
)


class MergeForge(PullForge, turn.TurnForge, Protocol):
    """The forge, with what landing a pull request takes."""

    def required_checks(self, number: int) -> list[Check]:
        """The pull request's required checks reported at its head; empty while none is."""
        ...

    def required_contexts(self) -> frozenset[str]:
        """The status contexts the protection of `forge.MAIN` requires, reported or not."""
        ...

    def merge(self, number: int, head: str) -> None:
        """Merge the pull request, provided the forge still holds `head` as its head."""
        ...

    def close(self, number: int, comment: str) -> None:
        """Close a ledger issue, with a comment."""
        ...

    def discussed(self, since: datetime) -> list[tuple[int, str]]:
        """Each comment on a pull request updated `since` then, whoever wrote it: the pull request, and the body."""
        ...

    def landing(self, number: int) -> Landing | None:
        """Where the pull request landed; None for one that has not merged."""
        ...


class Repository(Protocol):
    """The `jj` repository the dispatcher's checkout and every workspace share."""

    #: The root of the checkout the dispatcher runs in.
    @property
    def root(self) -> Path: ...

    def fetch(self) -> None:
        """Fetch from the forge, once the commits `main` does not contain are logged (dispatch.md §1.2)."""
        ...

    def commit(self, revision: str) -> str | None:
        """The full id of the one commit `revision` names; None where it names none, or several."""
        ...

    def fork(self, commit: str) -> str | None:
        """Where `commit` leaves the forge's `main`; None where it is on `main` itself, or not in the store."""
        ...

    def forked_at(self, commit: str) -> datetime:
        """When the commit at `commit`'s fork point was committed."""
        ...

    def below(self, commit: str) -> list[str]:
        """The commits between the forge's `main` and `commit`, the nearest to `commit` first.

        Empty where one of them is a merge, or the store does not hold `commit`.
        """
        ...

    def contains(self, commit: str, ancestor: str) -> bool:
        """Whether `ancestor` is `commit` or below it; False for a commit the store does not hold."""
        ...

    def carries(self, landing: Landing, commit: str, start: str) -> bool:
        """Whether what `landing` put on `main` is `commit`'s change since `start`.

        It is where the landing's tree is a three-way merge of that change
        onto the commit it landed on, in every path the merge does not
        conflict in. A path it conflicts in is compared with nothing.
        """
        ...

    def rebase_of(self, reported: str, head: str, start: str | None, onto: str | None = None) -> bool:
        """Whether `head` is `reported`'s change carried forward, along the forge's `main` or onto `onto`, or folded.

        `reported`'s change is what it makes since `start`, or since its fork
        point where that is None; a commit's fork point is where it leaves
        `main@origin`. `head` stands on `onto`, or on its fork point where
        that is None, which is then `reported`'s or a descendant of it.
        `head`'s tree is exactly what a three-way merge of `reported`'s change
        onto that commit gives: a rebase onto a later `main`, a fold of the
        branch's commits into fewer, and a rebase whose hunks `main` already
        carries are all that, and a change to a single byte of what was
        reported is not. A merge that conflicts, and a commit the store does
        not hold, are no rebase. What another comparison would let through is
        dispatch.md §2.1.
        """
        ...

    def rebase(self, branch: str, start: str | None) -> None:
        """Rebase `branch`'s commits above `start` onto the forge's `main`, or all of its own where that is None."""
        ...

    def conflicted(self, branch: str) -> bool:
        """Whether a commit of `branch` above the forge's `main` holds a conflict."""
        ...

    def push(self, branch: str) -> None: ...

    def workspaces(self) -> list[str]: ...

    def workspace_root(self, name: str) -> Path: ...

    def forget(self, name: str) -> None: ...


def _symbol(name: str) -> str:
    """`name` as a `jj` revset string literal, which no character in a name can break out of."""
    return '"' + name.replace('\\', '\\\\').replace('"', '\\"') + '"'


@dataclass(frozen=True)
class Jj:
    """`Repository` through the `jj` and `git` on `PATH`, run in the checkout at `root`, which `jj` colocates.

    The workspaces are listed by `hooks.Jj`, which reads the store without
    snapshotting a working copy.
    """

    root: Path
    #: How long one call may take; a fetch or a push is network work.
    timeout: float = 300

    def _run(self, *args: str, program: str = 'jj', answers: Collection[int] = (0,)) -> str:
        return run_local([program, *args], self.root, timeout=self.timeout, answers=answers)

    def fetch(self) -> None:
        unmerged = self._run('log', '-r', 'mutable() & ~::main & ~empty()', '--no-graph', '-T', 'builtin_log_oneline')
        log.info('the commits main does not contain, before the fetch:\n%s', unmerged.rstrip() or '  none')
        _ = self._run('git', 'fetch')

    def commit(self, revision: str) -> str | None:
        try:
            ids = self._run('log', '-r', revision, '--no-graph', '-T', 'commit_id ++ "\\n"').split()
        except ForgeError:
            return None
        return ids[0] if len(ids) == 1 else None

    def fork(self, commit: str) -> str | None:
        fork = self.commit(f'heads(::{commit} & ::main@origin)')
        return fork if fork is not None and fork != commit else None

    def forked_at(self, commit: str) -> datetime:
        seconds = self._run('show', '-s', '--format=%ct', self.fork(commit) or commit, program='git')
        return datetime.fromtimestamp(int(seconds), UTC)

    def below(self, commit: str) -> list[str]:
        if self.commit(commit) is None:
            return []
        branch = f'main@origin..{commit}'
        listed = self._run(
            'log', '-r', branch, '--no-graph', '-T', 'commit_id ++ if(parents.len() > 1, " merge") ++ "\\n"'
        ).splitlines()
        return [] if any(' ' in line for line in listed) else [line for line in listed if line != commit]

    def contains(self, commit: str, ancestor: str) -> bool:
        return self.commit(f'{ancestor} & ::{commit}') is not None

    def _merged(self, start: str, onto: str, commit: str) -> tuple[str, set[str]]:
        """The tree of a three-way merge of `commit`'s change since `start` onto `onto`, and the paths in conflict."""
        flags = ('--write-tree', '--no-messages', '--name-only', '-z', f'--merge-base={start}')
        # It exits 1 where the merge conflicts.
        merged = self._run('merge-tree', *flags, onto, commit, program='git', answers=(0, 1))
        tree, *conflicts = merged.rstrip('\0').split('\0')
        return tree, set(conflicts)

    def carries(self, landing: Landing, commit: str, start: str) -> bool:
        try:
            tree, conflicts = self._merged(start, landing.base, commit)
            differing = self._run(
                'diff-tree', '-r', '--no-renames', '--name-only', '-z', tree, landing.tip, program='git'
            )
        except ForgeError:
            return False
        return set(differing.rstrip('\0').split('\0')) - {''} <= conflicts

    def rebase_of(self, reported: str, head: str, start: str | None, onto: str | None = None) -> bool:
        reported_fork, head_fork = self.fork(reported), self.fork(head)
        if reported_fork is None or head_fork is None:
            return False
        if onto is None and not self.contains(head_fork, reported_fork):
            return False
        try:
            merged, conflicts = self._merged(start or reported_fork, onto or head_fork, reported)
            tree = self._run('rev-parse', f'{head}^{{tree}}', program='git')
        except ForgeError:
            return False
        return not conflicts and merged == tree.strip()

    def rebase(self, branch: str, start: str | None) -> None:
        moved = ('-b', _symbol(branch)) if start is None else ('-s', f'roots({start}..{_symbol(branch)})')
        _ = self._run('rebase', *moved, '-d', 'main@origin')

    def conflicted(self, branch: str) -> bool:
        revset = f'main@origin..{_symbol(branch)}'
        return 'conflict' in self._run('log', '-r', revset, '--no-graph', '-T', 'if(conflict, "conflict\\n")')

    def push(self, branch: str) -> None:
        _ = self._run('git', 'push', '--bookmark', branch)

    def workspaces(self) -> list[str]:
        return hooks.Jj(self.root).workspaces()

    def workspace_root(self, name: str) -> Path:
        return Path(self._run('workspace', 'root', '--name', name).strip())

    def forget(self, name: str) -> None:
        _ = self._run('workspace', 'forget', name)


def own_shas(body: str) -> list[str]:
    """The commits a comment names by twelve characters or more, in order, outside the places it names at another head."""
    return _SHA.findall(AT.sub(' ', body))


def head_read(body: str) -> str | None:
    """The head a review read, as it names it: the first commit it names, whether or not the local store holds it.

    A commit it names after that is only cited, so where the store lacks the
    first, no other stands in for it. None where the review names no commit.
    """
    return next(iter(own_shas(body)), None)


def _read(body: str, head: str) -> bool:
    """Whether `body` is a review comment, and the head it read is `head`."""
    named = head_read(body) if REVIEW_HEADING.match(body.lstrip()) else None
    return named is not None and head.startswith(named)


@dataclass(frozen=True)
class Stacked:
    """The merged pull request a branch is stacked on."""

    #: The head of it the branch was built on, after which the branch's own commits begin.
    start: str
    #: Where it landed.
    landing: Landing

    def under(self, below: Sequence[str]) -> str | None:
        """The head of it a branch over the commits `below` still stands on; None where the branch left it.

        That is the head the branch was built on, or the one it merged at,
        where its own rebase carried the branch along.
        """
        return next((head for head in (self.landing.head, self.start) if head in below), None)


def _stacked(forge: MergeForge, repository: Repository, commit: str) -> Stacked | None:
    """The merged pull request `commit` is stacked on; None where nothing says it is.

    The lower pull request may have been rebased, folded and merged since, and
    its branch deleted, and what still names the head it had is its reviews:
    a review comment names the head it read (dispatch.md §3). So the branch's
    own commits begin after the nearest commit below `commit` that a review of
    a merged pull request read, provided what that pull request put on `main`
    is that commit's change (`Repository.carries`). Where it is not, the lower
    pull request changed after `commit` was built on it: nothing says where
    the branch's own commits begin, and rebased whole it could land again what
    the lower one dropped, so it raises `StackUntold`.
    """
    below, main = repository.below(commit), repository.commit('main@origin')
    if not below or main is None:
        return None
    since = repository.forked_at(commit)
    log.info(
        "looking for a merged pull request %s is stacked on: listing the pull requests' comments since %s "
        '(usually a few seconds)',
        commit[:12],
        since.date(),
    )
    discussed = forge.discussed(since)

    def under(commits: list[str], onto: str) -> Stacked | None:
        for index, head in enumerate(commits):
            other: list[int] = []
            for number in sorted({number for number, body in discussed if _read(body, head)}):
                landing = forge.landing(number)
                if landing is None or not repository.contains(onto, landing.tip):
                    continue
                if not any(_read(c.body, head) for c in forge.pull_request(number).comments if c.mine):
                    continue
                # The lower pull request may be stacked itself, on one that landed before it.
                lower = under(commits[index + 1 :], landing.base)
                start = lower.start if lower is not None else repository.fork(head)
                if start is not None and repository.carries(landing, head, start):
                    log.info('%s, below %s, landed with #%d as %s', head[:12], commit[:12], number, landing.tip[:12])
                    return Stacked(head, landing)
                other.append(number)
            if other:
                raise StackUntold(
                    f'{commit} is built on {head}, which a review of the merged {", ".join(f"#{n}" for n in other)} '
                    'read, and what landed on main is another change than it, so nothing says where the commits of '
                    'its own begin: it goes back to the builder, to be rebased onto main as a fix cycle (§2 rule 4)'
                )
        return None

    return under(below, main)


def _rebased(forge: MergeForge, repository: Repository, reported: str, head: str) -> bool:
    """Whether `head` is `reported` rebased or folded, by its own commits alone where it is stacked."""
    stacked = _stacked(forge, repository, reported)
    if stacked is None:
        return repository.rebase_of(reported, head, None)
    onto = stacked.under(repository.below(head))
    if onto is not None:
        return repository.rebase_of(reported, head, stacked.start, onto)
    fork = repository.fork(head)
    landed = fork is not None and repository.contains(fork, stacked.landing.tip)
    return repository.rebase_of(reported, head, stacked.start if landed else None)


def _own(forge: MergeForge, repository: Repository, reported: str, local: str) -> str | None:
    """The commit `local`'s own commits begin after, where it still holds those of a pull request that merged."""
    below = repository.below(local)
    stacked = _stacked(forge, repository, reported) if below else None
    return stacked.under(below) if stacked is not None else None


def _review(dispatch: Dispatched, pull: PullRequest, head: str) -> Refusal | None:
    """The refusal when no review dispatched for the pull request names `head` on it."""
    reviews = [
        r
        for d in dispatch.ending
        for r in d.records
        if r.front is not None and r.front.role is Role.REVIEW and r.front.pr == pull.number
    ]
    if not reviews:
        return Refusal(
            Precondition.REVIEW,
            f'no review of #{pull.number} is dispatched on #{dispatch.issue.number} (§3)',
        )
    named = any(
        REVIEW_HEADING.match(comment.body.lstrip()) and any(map(head.startswith, own_shas(comment.body)))
        for comment in pull.comments
        if comment.mine
    )
    if not named:
        return Refusal(
            Precondition.REVIEW,
            f'no review comment on #{pull.number}, a heading `## Review …` first, names the reported head {head} '
            f'by its first {SHORT_SHA} characters or more (§3)',
        )
    return None


def _closing(pull: PullRequest, dispatch: Dispatched) -> set[int]:
    """The issues the merge closes: each the description closes, and the dispatch's own where its record says so."""
    own = {dispatch.issue.number} if dispatch.front.closes else set[int]()
    return {int(n) for n in ledger.CLOSES.findall(pull.body)} | own


@dataclass(frozen=True)
class Standing:
    """An issue the merge closes, and what on it the merge does not end."""

    issue: int
    #: Its live dispatches the merge does not end.
    live: tuple[record.Dispatch, ...] = ()
    #: Why its records do not read, where they do not.
    unreadable: RecordUnreadable | None = None


def _standing(forge: MergeForge, pull: PullRequest, dispatch: Dispatched) -> list[Standing]:
    """Each issue the merge closes that carries a live dispatch the merge does not end, or records that do not read.

    The merge ends dispatches on its own issue only, so on its own issue the
    ones it does not end are those beside the pull request's, and on any
    other issue every live one. A dispatch is live only while its issue
    carries a claim label, so an issue without one is not read further.
    """
    number = dispatch.issue.number
    found: list[Standing] = []
    for issue in sorted(_closing(pull, dispatch)):
        if issue == number:
            if dispatch.others:
                found.append(Standing(issue, live=dispatch.others))
            continue
        if not ledger.claimed(forge.issue(issue)):
            continue
        try:
            live = record.dispatches(issue, forge.comments(issue))
        except RecordUnreadable as exc:
            found.append(Standing(issue, unreadable=exc))
            continue
        if live:
            found.append(Standing(issue, live=live))
    return found


def _refusal(pull: PullRequest, dispatch: Dispatched, standing: Standing) -> Refusal:
    """The refusal of a merge that would close `standing`'s issue, with its remedy."""
    issue = standing.issue
    if standing.unreadable is not None:
        return Refusal(
            Precondition.RECORD_UNREADABLE,
            f'the description closes #{issue}, which carries a claim label and records that do not read, so '
            f'nothing says no dispatch on it is live: {standing.unreadable}. End its claim with '
            f"`dispatch abandon {issue}` on the operator's word, or name #{issue} with `Refs` instead",
        )
    names = '; '.join(str(d.name) for d in standing.live)
    abandon = (
        f'End each that has no pull request to merge with `dispatch abandon {issue} --dispatch <workspace or branch>`, '
        'merge the others first, or '
    )
    if issue == dispatch.issue.number and dispatch.front.closes:
        return Refusal(
            Precondition.OTHERS_LIVE,
            f'the record closes #{issue}, and these dispatches on it are live: {names}. '
            f'{abandon}brief this one to leave the issue open',
        )
    return Refusal(
        Precondition.OTHERS_LIVE,
        f'the description closes #{issue}, and these dispatches on it are live, which merging #{pull.number} does '
        f'not end: {names}. {abandon}name #{issue} with `Refs` instead',
    )


@dataclass(frozen=True)
class Checked:
    """What `check` read: the pull request, its dispatch, the head the forge holds that may land, the refusals."""

    pull: PullRequest
    dispatch: Dispatched
    #: The reported head, or the dispatcher's rebase of it the forge holds.
    head: str
    refusals: tuple[Refusal, ...]


def check(
    forge: MergeForge, repository: Repository, number: int, reported: str, session: str, remains: str | None
) -> Checked:
    """The pull request, its dispatch, and every precondition its merge fails. Raises `PullUnreadable`."""
    log.info('reading #%d', number)
    pull = forge.pull_request(number)
    merged = pull.state == MERGED
    dispatch = dispatched(forge, pull, ended=merged)
    refusals: list[Refusal] = []
    if pull.state == 'CLOSED':
        refusals.append(Refusal(Precondition.CLOSED, f'#{number} is closed without a merge'))
    live = dispatch.builder.live
    if live.session != session:
        refusals.append(
            Refusal(Precondition.NOT_HELD, f'#{dispatch.issue.number} is claimed by dispatcher session {live.session}')
        )
    closes = dispatch.front.closes
    if closes is None:
        refusals.append(
            Refusal(Precondition.DESCRIPTION, f'the record of #{dispatch.issue.number} says nothing of `closes`')
        )
    if closes is False and not (remains and remains.strip()):
        refusals.append(
            Refusal(
                Precondition.REMAINS,
                f'the record leaves #{dispatch.issue.number} open, and its comment says what remains: '
                "pass `--remains '<what remains>'`",
            )
        )
    if merged:
        return Checked(pull, dispatch, pull.head, tuple(refusals))
    refusals += [_refusal(pull, dispatch, standing) for standing in _standing(forge, pull, dispatch)]
    rfc = dispatch.front.rfc
    if rfc is not None and not pull.title.startswith(f'{rfc}:'):
        refusals.append(Refusal(Precondition.RFC_TITLE, f'the title of #{number} does not lead with `{rfc}:`'))
    if closes is not None:
        refusals += [
            Refusal(Precondition.DESCRIPTION, problem)
            for problem in prbody.lint(pull.body, issue=dispatch.issue.number, closes=closes)
        ]
    if not FULL_SHA.fullmatch(reported):
        refusals.append(Refusal(Precondition.HEAD, f'{reported!r} is not a full 40-character SHA'))
    elif pull.head != reported:
        moved = (
            f"#{number}'s head on the forge is {pull.head}, neither the reported {reported} nor a rebase of it onto "
            "main: someone else moved the branch (§2 rule 8), and the forge's timeline names when"
        )
        try:
            rebased = _rebased(forge, repository, reported, pull.head)
        except StackUntold as exc:
            rebased, moved = False, f"#{number}'s head on the forge is {pull.head}, not the reported {reported}: {exc}"
        if rebased:
            log.info(
                "#%d's head %s is this checkout's rebase of the reported %s", number, pull.head[:12], reported[:12]
            )
        else:
            refusals.append(Refusal(Precondition.HEAD, moved))
    review = _review(dispatch, pull, reported)
    if review is not None:
        refusals.append(review)
    return Checked(pull, dispatch, pull.head, tuple(refusals))


def _wait(what: str, deadline: float, wait: Wait, done: Callable[[], bool]) -> None:
    """Read `done` until it holds or `deadline` passes, when it raises `Stopped`.

    A read the forge fails is logged and read again: one failed call is no
    answer to what is waited for.
    """
    while True:
        try:
            if done():
                return
        except ForgeError as exc:
            log.warning('reading %s failed, reading again: %s', what, exc)
        if wait.clock() >= deadline:
            raise Stopped(f'the wait for {what} ran out; nothing was merged')
        wait.sleep(wait.poll)


def _settled(what: str, read: Callable[[], list[Check]], deadline: float, wait: Wait) -> list[Check]:
    """Read `read` until it reports a check and none of them is pending, and return that reading."""
    seen: list[Check] = []

    def finished() -> bool:
        checks = read()
        if checks != seen:
            seen[:] = checks
            log.info('  %s', ', '.join(f'{c.name}: {c.bucket}' for c in checks) or 'none reported yet')
        return bool(checks) and all(c.bucket is not Bucket.PENDING for c in checks)

    _wait(what, deadline, wait, finished)
    return seen


def _checks(forge: MergeForge, number: int, head: str, wait: Wait, deadline: float) -> list[Check]:
    """Wait for the reported required checks at `head` to finish, and return them; `Stopped` on any that failed."""
    log.info(
        "waiting for #%d's required checks at %s (usually ten to twenty minutes; giving up after %.0f minutes)",
        number,
        head[:12],
        max(0.0, deadline - wait.clock()) / 60,
    )
    seen = _settled(f"#{number}'s required checks", lambda: forge.required_checks(number), deadline, wait)
    red = [c for c in seen if c.bucket in RED]
    if red:
        raise Stopped(f"#{number}'s required checks at {head}: {', '.join(f'{c.name} {c.bucket}' for c in red)}")
    return seen


def _red_previews(checks: list[Check]) -> list[Check]:
    return [c for c in checks if PREVIEW.fullmatch(c.name) and c.bucket in RED]


def _named(check: Check, head: str) -> str:
    """A check that did not pass, by its name, what it reported, the head, and its run."""
    return f'{check.name} {check.bucket} at {head}' + (f', run {check.link}' if check.link else '')


def _previews(forge: MergeForge, number: int, head: str, wait: Wait, deadline: float) -> list[Check]:
    """Wait for the stack previews at `head` to finish, and return each that failed or was cancelled.

    A skipped preview, the job standing down where no stack is touched,
    passes. preview.yml reports a preview check on every pull request, the
    skipped job included, so a head that reports none yet is waited on
    rather than read as passing.
    """
    log.info(
        "waiting for #%d's stack previews at %s, the checks named `preview` or `preview (<stack>)` (usually finished "
        'beside the required checks, a preview taking a few minutes; giving up after %.0f minutes)',
        number,
        head[:12],
        max(0.0, deadline - wait.clock()) / 60,
    )

    def previews() -> list[Check]:
        return [c for c in forge.checks(number) if PREVIEW.fullmatch(c.name)]

    what = f"#{number}'s stack previews, the checks named `preview` or `preview (<stack>)`"
    return _red_previews(_settled(what, previews, deadline, wait))


def _reports(forge: MergeForge, number: int, head: str) -> Callable[[], bool]:
    """Whether the forge reports `head` as the head of pull request `number`, read afresh on each call."""
    return lambda: forge.pull_request(number).head == head


def _merge_state(forge: MergeForge, number: int, wait: Wait) -> str:
    """The pull request's merge state once the forge has worked it out: `MERGED` where it merged."""
    state: list[str] = []

    def known() -> bool:
        pull = forge.pull_request(number)
        state[:] = [MERGED if pull.state == MERGED else pull.merge_state]
        return state[0] != UNKNOWN

    _wait(f"#{number}'s merge state", wait.clock() + wait.head, wait, known)
    return state[0]


def _refused_late(number: int, refusals: Sequence[Refusal]) -> Stopped:
    """The stop on a precondition found failing after `check`, saying each refusal.

    A claim made since is refused as `check` would refuse it now. A stacked
    branch whose start nothing says is one `check` refuses only where the
    forge's head is not the reported one.
    """
    return Stopped(f'#{number} is refused after its check: {"; ".join(map(str, refusals))}. Nothing was merged')


def _refuse_claimed_since(forge: MergeForge, pull: PullRequest, front: FrontMatter) -> None:
    """Read the issues the merge closes again, and raise `Stopped` on what `check` would now refuse the merge for.

    That is a live dispatch the merge does not end, or records that do not
    read, on an issue it closes (`_standing`). The pull request's own dispatch
    ended since, by `dispatch abandon`, stops it too. `front` is the front matter
    the merge was checked under, and the pull request's own issue and those
    it closes are all that is read, so that little can land after it.
    """
    log.info('reading again what is live on the issues #%d closes (usually a few seconds)', pull.number)
    try:
        dispatch = replace(dispatched(forge, pull, on=front.issue), front=front)
    except PullUnreadable as exc:
        raise Stopped(f'{exc}. Nothing was merged') from exc
    standing = _standing(forge, pull, dispatch)
    if standing:
        raise _refused_late(pull.number, [_refusal(pull, dispatch, s) for s in standing])


def _merges(
    forge: MergeForge, pull: PullRequest, front: FrontMatter, head: str, wait: Wait, word: Word | None
) -> tuple[str, ...] | None:
    """Merge at `head` once the checks pass; None where `main` moved under it.

    Where it merged, it returns the stack previews at `head` it went past on
    the operator's `word`, each named. A stack preview that failed or was
    cancelled and that `word` does not name stops it, naming each such
    preview and its run. So does a dispatch claimed during the wait that the
    merge would close an issue under, read each time right before the merge
    is asked for (`_refuse_claimed_since`), `front` being the front matter the
    merge was checked under.
    A merge the forge refuses is read by its merge state. `BEHIND` is `main`
    moving, which goes round again. `BLOCKED` while a required context is
    still unreported waits, within the same bound, until every required
    context is reported, and only then waits on the checks and asks for the
    merge again. Anything else stops, naming the state.
    """
    number = pull.number
    deadline = wait.clock() + wait.checks
    while True:
        reported = _checks(forge, number, head, wait, deadline)
        licensed, unlicensed = _licensed(_previews(forge, number, head, wait, deadline), word)
        if unlicensed:
            raise Stopped(
                f"#{number}'s stack previews did not pass, and no operator's word names them: "
                f'{"; ".join(_named(c, head) for c in unlicensed)}. Nothing was merged. {_WAY}'
            )
        named = tuple(_named(c, head) for c in licensed)
        for passing in named:
            log.warning("past on the operator's word: %s", passing)
        _refuse_claimed_since(forge, pull, front)
        log.info('merging #%d at %s', number, head[:12])
        try:
            forge.merge(number, head)
        except ForgeError as exc:
            log.warning('the forge did not merge #%d: %s', number, exc)
        state = _merge_state(forge, number, wait)
        if state == MERGED:
            return named
        if state == BEHIND:
            log.info('#%d is %s: main moved under it, going round again', number, BEHIND)
            return None
        contexts = forge.required_contexts() if state == BLOCKED else frozenset[str]()
        unreported = sorted(contexts - {c.name for c in reported})
        if not unreported:
            raise Stopped(f'the forge did not merge #{number} at {head}: its merge state is {state}')
        log.info('#%d is %s with %s not reported yet; waiting for them', number, state, ', '.join(unreported))
        _wait(
            f"#{number}'s required contexts {', '.join(unreported)} to be reported (its merge state is {state})",
            deadline,
            wait,
            _all_reported(forge, number, contexts),
        )


def _all_reported(forge: MergeForge, number: int, contexts: frozenset[str]) -> Callable[[], bool]:
    """Whether every one of `contexts` is among the pull request's reported checks, read afresh on each call."""
    return lambda: contexts <= {c.name for c in forge.required_checks(number)}


def _land(
    forge: MergeForge,
    repository: Repository,
    pull: PullRequest,
    front: FrontMatter,
    head: str,
    reported: str,
    wait: Wait,
    word: Word | None,
) -> tuple[str, ...]:
    """Bring the branch up to date, push it, and merge it once its checks pass; `Stopped` where it cannot.

    `front` is the front matter the merge was checked under, and `head` what
    the forge holds: the reported head, or the dispatcher's rebase of it. It
    returns the stack previews at the merged head it went past on the
    operator's `word`, each named.
    """
    expected = head
    #: Whether this run has pushed, after which nothing it hits is a refusal.
    pushing = False
    for attempt in range(1, ATTEMPTS + 1):
        try:
            log.info('fetching (attempt %d of %d)', attempt, ATTEMPTS)
            repository.fetch()
            forge_head = forge.pull_request(pull.number).head
            remote = repository.commit(f'{_symbol(pull.branch)}@origin')
            if forge_head != expected or remote != expected:
                raise Stopped(
                    f"#{pull.number}'s head is {forge_head} on the forge and {remote} as fetched, not {expected}: "
                    'someone else moved the branch (§2 rule 8); nothing was merged'
                )
            local = repository.commit(_symbol(pull.branch))
            if local is None:
                raise Stopped(f'the bookmark {pull.branch} names no single commit here; nothing was merged')
            if local != expected and not _rebased(forge, repository, reported, local):
                raise Stopped(
                    f'the bookmark {pull.branch} here holds another change than {reported}, which the push would '
                    'carry; nothing was merged'
                )
            log.info("rebasing %s onto the forge's main", pull.branch)
            repository.rebase(pull.branch, _own(forge, repository, reported, local))
            if repository.conflicted(pull.branch):
                raise Stopped(
                    f'{pull.branch} conflicts with main once rebased: it goes back to the builder as a fix cycle '
                    '(§2 rule 4); nothing was merged'
                )
            pushed = repository.commit(_symbol(pull.branch))
            if pushed is None:
                raise Stopped(f'the bookmark {pull.branch} names no single commit after the rebase; nothing was merged')
            if pushed != expected:
                log.info('pushing %s at %s', pull.branch, pushed[:12])
                pushing = True
                repository.push(pull.branch)
            log.info('waiting for the forge to report %s as the head of #%d', pushed[:12], pull.number)
            _wait(
                f'the forge to report {pushed} as the head of #{pull.number}',
                wait.clock() + wait.head,
                wait,
                _reports(forge, pull.number, pushed),
            )
            expected = pushed
            passed = _merges(forge, pull, front, pushed, wait, word)
            if passed is not None:
                return passed
        except StackUntold as exc:
            raise _refused_late(pull.number, [Refusal(Precondition.HEAD, str(exc))]) from exc
        except ForgeError as exc:
            if not pushing:
                raise
            raise Stopped(
                f'#{pull.number} stopped after this run pushed it: {exc}. Nothing was merged, and '
                f'`dispatch merge {pull.number} {reported}` takes it up again'
            ) from exc
    raise Stopped(f'#{pull.number} did not merge in {ATTEMPTS} attempts, main moving each time')


def _under_workspaces(root: Path) -> bool:
    return root.parent.name == 'workspaces' and root.parent.parent.name == '.claude'


def _ending(dispatch: Dispatched) -> tuple[record.Name, ...]:
    """The live dispatches a merge of the pull request ends, which its `end` record names; empty once it is posted."""
    live = {d.name for d in dispatch.live}
    return tuple(d.name for d in dispatch.ending if d.name in live)


def _why(standing: Standing) -> str:
    """Why the merge leaves `standing`'s issue open."""
    if standing.unreadable is not None:
        return f'its records do not read: {standing.unreadable}'
    return '; '.join(f'{d.name} is live on it' for d in standing.live)


def close_out(
    forge: MergeForge,
    repository: Repository,
    pull: PullRequest,
    front: FrontMatter,
    session: str,
    remains: str | None,
    waiver: Waiver | None = None,
    *,
    built: products.Products,
) -> None:
    """End the dispatches of a merged pull request, skipping each step that is done already.

    `front` is the front matter the merge was checked under, which says
    whether the merge closes the issue. The dispatches are read here, and once
    more right before the claim label comes off, so one claimed since the
    check that the merge does not end keeps the label on, its workspace
    standing and its issue open, whichever of the two readings finds it.
    Raises `PullUnreadable` where a record posted since does not read, with
    the label left on.

    The steps: each issue the merge closes (`_closing`) closed where the
    merge left it open, except one a live dispatch the merge does not end
    stands on or whose records do not read (`_standing`); or the comment on
    what remains; the `end` record naming the dispatches it ends, and quoting
    `waiver`; the claim label, once no dispatch on the issue is live; each
    issue excepted above, as the second reading finds them, reopened where the
    description's keyword or this close-out closed it; the directory under `built`'s root of each
    dispatch it ends that no live dispatch names, and its workspace, where the
    workspace is gone already as where it stands. A directory that cannot be
    removed is left with a warning, and the steps after it go on.
    """
    dispatch = replace(dispatched(forge, pull, ended=True, on=front.issue), front=front)
    number = dispatch.issue.number
    closing = _closing(pull, dispatch)
    for standing in _standing(forge, pull, dispatch):
        log.warning('not closing #%d: %s', standing.issue, _why(standing))
        closing.discard(standing.issue)
    for issue in sorted(closing):
        if forge.issue(issue).open:
            log.info('closing #%d, which the merge left open', issue)
            forge.close(issue, f'Closed by {pull.url}, merged through `dispatch merge`.')
    if not dispatch.front.closes:
        said = any(c.mine and pull.url in c.body and REMAINS in c.body for c in forge.comments(number))
        if not said:
            log.info('commenting on #%d what remains', number)
            forge.comment(number, f'{pull.url} merged, and leaves this issue open. {REMAINS} {remains}')
    ending = _ending(dispatch)
    if ending:
        log.info('posting the end record on #%d for %s', number, '; '.join(map(str, ending)))
        forge.comment(number, Record(event=Event.END, session=session, waiver=waiver, ends=ending).render())
    last = replace(dispatched(forge, pull, ended=True, on=number), front=front)
    live = last.live
    if live:
        log.info('leaving `%s` on #%d, where %d dispatches stay live', ledger.CLAIMED, number, len(live))
    elif ledger.claimed(last.issue):
        forge.relabel(number, remove=[ledger.CLAIMED])
    for left in _standing(forge, pull, last):
        if not forge.issue(left.issue).open:
            log.warning('reopening #%d, which is closed: %s', left.issue, _why(left))
            forge.reopen(left.issue, f'Reopened at the merge of {pull.url}: {_why(left)}.')
    standing = repository.workspaces()
    kept = {d.name.workspace for d in live}
    names = dict.fromkeys(
        d.name.workspace for d in dispatch.ending if d.name.workspace is not None and d.name.workspace not in kept
    )
    for name in names:
        try:
            built.remove(name)
        except products.NameRefused as exc:
            log.warning('left the workspace %s and its directory standing: %s', name, exc)
            continue
        except products.NotRemoved as exc:
            log.warning('%s', exc)
        if name in standing:
            root = repository.workspace_root(name)
            if root.resolve() == repository.root.resolve() or not _under_workspaces(root):
                log.warning(
                    'left the workspace %s standing: %s is the checkout this runs in, or not a workspace', name, root
                )
                continue
            log.info('forgetting the workspace %s', name)
            repository.forget(name)
        else:
            # Forgotten already, by a run that stopped before its directory went.
            root = repository.root / '.claude' / 'workspaces' / name
        products.remove(root, f'the workspace {name}')


def merge(
    forge: MergeForge,
    repository: Repository,
    number: int,
    reported: str,
    session: str,
    *,
    remains: str | None = None,
    operator_word: str | None = None,
    past: Sequence[str] = (),
    wait: Wait | None = None,
    built: products.Products,
) -> PullRequest:
    """Merge pull request `number` at the head its builder `reported`, and end its dispatch.

    `built` is where the close-out finds the directory of each dispatch it
    ends.

    `operator_word` licenses going past the stack previews `past` names
    (`Word`), and the `end` record quotes it beside each of them that did
    not pass at the head that merged. A run that posts the `end` record of
    a pull request merged already reads the previews at its head first, and
    stops without posting it while one is red that no word names. Raises
    `WordRefused` for a blank word, `PastRefused` for previews named with no
    word, `Refused` with nothing changed but the turn's label, which is off
    again, and `Stopped` part way.
    """
    refuse_blank_word(operator_word)
    if past and operator_word is None:
        raise PastRefused(f"{', '.join(past)} named to go past with no operator's word to license it")
    word = Word(operator_word, frozenset(past)) if operator_word is not None else None
    wait = wait or Wait()

    def pass_check() -> Checked:
        checked = check(forge, repository, number, reported, session, remains)
        if checked.refusals:
            raise Refused(checked.refusals)
        return checked

    checked = pass_check()
    passed: tuple[str, ...] = ()
    landed = False
    if checked.pull.state != MERGED:
        with turn.taken(forge, number, wait) as took:
            checked = pass_check() if took else checked
            # Someone may have merged it by hand in the wait.
            if checked.pull.state != MERGED:
                front = checked.dispatch.front
                passed = _land(forge, repository, checked.pull, front, checked.head, reported, wait, word)
                landed = True
    head = checked.pull.head
    if landed:
        log.info('#%d is merged', number)
    elif _ending(checked.dispatch):
        log.info('#%d is merged already; reading the stack previews at its head %s', number, head[:12])
        licensed, unlicensed = _licensed(_red_previews(forge.checks(number)), word)
        if unlicensed:
            raise Stopped(
                f"#{number} is merged with stack previews at its head that did not pass, and no operator's word "
                f'names them: {"; ".join(_named(c, head) for c in unlicensed)}. Its end record is not posted. {_WAY}'
            )
        passed = tuple(_named(c, head) for c in licensed)
    else:
        log.info('#%d is merged already, and its end record is posted', number)
    waiver = Waiver(quote=word.quote, passed=passed) if word is not None and passed else None
    try:
        close_out(forge, repository, checked.pull, checked.dispatch.front, session, remains, waiver, built=built)
    except (ForgeError, OSError, PullUnreadable) as exc:
        again = f'dispatch merge {number} {reported}' + (f' {word.flags()}' if waiver is not None and word else '')
        raise Stopped(f'#{number} is merged, and its close-out stopped: {exc}. `{again}` finishes it') from exc
    return forge.pull_request(number)
