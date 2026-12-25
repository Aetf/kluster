"""What `dispatch merge` holds each pull request to before it lands, and how it ends the pull request's dispatch after.

`check` reads the forge and returns every precondition a landing fails, so a
refused one reports all of them at once and has changed nothing: a live
dispatch of a builder or of a design opened the pull request
(`prcheck.dispatched`), and this session holds it; its title
leads with the record's RFC slice; its description holds the form of
dispatch.md §1.1 for the record's `closes`; no issue the merge closes carries
a live dispatch the merge does not end, or records that do not read; a review
dispatched for the pull request left a comment naming the head the agent that
opened it reported; and the forge's head is that reported head, or the
dispatcher's own rebase of it (§2 rule 8). `refuse_claimed_since` reads again,
right before the landing, what a claim made since would refuse.

Of a pull request merged already `check` reads less, and from the forge alone,
since any session may close it out by its ready record.

**A branch is judged and moved by its own commits.** They are the ones that
make the change of the reported head since the commit it was built on, which
is where the branch left `main`, or the head of a pull request it is stacked
on (`starts_after`). `own_commits` finds them in any head of the branch,
where they stand on `main` or on other branches' commits: that pull request's,
or those of the members of a train below it (`train`). A commit under them
that no other branch is known by is somebody's work on this one, and the head
is refused.

`close_out` ends the pull request's dispatches once it has merged, which are
every dispatch on its branch and each on its issue whose `pr` it is, and
nothing else on the issue. Each of its writes is skipped where it is made
already, and the claim label comes off last, so a close-out that stopped after
any of them is finished by running it again, from any checkout.

The landing between the two is `train`'s.
"""

from __future__ import annotations

import logging
import re
import shlex
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, Self

from . import hooks, ledger, prbody, products, ready, record
from .brief import FrontMatter, Role
from .claim import Precondition, Refusal, refuse_blank_word
from .forge import MAIN, MERGED, ForgeError, Landing, PullForge, PullRequest, run_local, said
from .gates.tags import AT
from .prcheck import Dispatched, PullUnreadable, dispatched
from .ready import FULL_SHA, Ready, Word
from .record import Event, Record, RecordUnreadable, Waiver

log = logging.getLogger(__name__)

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


class Stopped(Exception):
    """A landing or a close-out stopped part way; it says what merged, and where the rest is."""


class StackUntold(Exception):
    """Nothing says where a stacked branch's own commits begin, though it stands on another pull request's.

    The branch's head is then refused: by `check`, or after it (`refused_late`).
    """


class PastRefused(ValueError):
    """Previews named to go past with no operator's word to license them; nothing was read or changed."""


@dataclass(frozen=True)
class Asked:
    """A pull request `dispatch merge` is asked to land, with what it takes for that one."""

    number: int
    #: The full SHA of the head the latest report of the agent that opened it names.
    reported: str
    #: What is left of an issue its merge leaves open.
    remains: str | None = None
    word: Word | None = None

    @classmethod
    def of(
        cls,
        number: int,
        reported: str,
        *,
        remains: str | None = None,
        operator_word: str | None = None,
        past: Collection[str] = (),
    ) -> Self:
        """The pull request as a command line gives it.

        Raises `WordRefused` for a blank word, and `PastRefused` for previews
        named with no word.
        """
        refuse_blank_word(operator_word)
        if past and operator_word is None:
            raise PastRefused(f"{', '.join(past)} named to go past with no operator's word to license it")
        word = Word(operator_word, frozenset(past)) if operator_word is not None else None
        return cls(number, reported, remains, word)

    def filled(self, stands: Ready) -> Self:
        """The pull request as its ready record `stands` has it, with what the command line gives in its place."""
        return replace(
            self, reported=stands.head, remains=self.remains or stands.remains, word=self.word or stands.word
        )

    def arguments(self) -> str:
        """The pull request as `dispatch merge` takes it on its command line."""
        given = [str(self.number), self.reported]
        if self.remains is not None:
            given.append(f'--remains {shlex.quote(self.remains)}')
        if self.word is not None:
            given += [f'--operator-word {shlex.quote(self.word.quote)}']
            given += [f'--past {shlex.quote(check)}' for check in sorted(self.word.past)]
        return ' '.join(given)


class MergeForge(PullForge, Protocol):
    """The forge, with what judging a pull request and ending its dispatch take."""

    def close(self, number: int, comment: str) -> None:
        """Close a ledger issue, once `comment` stands on it, which a call that stopped before may have posted."""
        ...

    def discussed(self, since: datetime) -> list[tuple[int, str]]:
        """Each comment on a pull request updated `since` then, whoever wrote it: the pull request, and the body."""
        ...

    def landing(self, number: int) -> Landing | None:
        """Where the pull request landed; None for one that has not merged."""
        ...

    def headed(self, commit: str) -> int | None:
        """The pull request whose head is `commit`."""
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

    def tips(self) -> dict[str, Tip]:
        """What each bookmark here names, those that name several commits left out."""
        ...

    def fetched(self, branch: str) -> str | None:
        """The head of `branch` on the forge, as the last fetch or push left it here."""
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

    def between(self, base: str, tip: str) -> list[str]:
        """The commits below `tip` down to `base`, neither among them, the nearest to `tip` first."""
        ...

    def changes(self, commit: str, start: str | None = None) -> dict[str, str]:
        """The change id of each commit from `commit` down to `start`, or to the forge's `main`, that one left out.

        `jj` gives a commit its change id when it is made, and every rewrite of it keeps it.
        """
        ...

    def foreign(self, head: str, reported: str, start: str | None) -> set[str]:
        """The commits under `head` that are other branches', where `reported`'s own commits begin after `start`.

        Each has the change id of a commit under `start`, or of one the forge
        has on `main`, or on a branch and there not under one of `reported`'s
        own commits, rewritten or not.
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

    def rebase_of(self, reported: str, head: str, start: str | None, onto: str) -> bool:
        """Whether `head`, above `onto`, is `reported`'s change carried forward onto `onto`, or folded there.

        `reported`'s change is what it makes since `start`, or since its fork
        point where that is None; a commit's fork point is where it leaves
        `main@origin`, and `head`'s is `reported`'s or a descendant of it.
        `head`'s tree is exactly what a three-way merge of `reported`'s change
        onto `onto` gives: a rebase onto a later `main`, a fold of the
        branch's commits into fewer, and a rebase whose hunks `onto` already
        carries are all that, and a change to a single byte of what was
        reported is not. A merge that conflicts, and a commit the store does
        not hold, are no rebase. What another comparison would let through is
        dispatch.md §2.1.
        """
        ...

    def rebase(self, branch: str, tip: str, count: int, onto: str) -> None:
        """Rebase the `count` commits up to `tip` onto `onto`, while `branch` names `tip`; nothing where it does not.

        What stands on them comes along, with its bookmarks.
        """
        ...

    def renew(self, branch: str, tip: str) -> None:
        """Give `tip` another id, its content as it is, while `branch` names it: a push then starts its runs again."""
        ...

    def conflicted(self, commit: str) -> bool:
        """Whether a commit from `commit` down to the forge's `main` holds a conflict."""
        ...

    def push(self, branches: Collection[str]) -> None:
        """Push each branch, provided the forge still holds the head of it that was last fetched or pushed."""
        ...

    def workspaces(self) -> list[str]: ...

    def workspace_root(self, name: str) -> Path: ...

    def holds_only(self, name: str, landed: Collection[str]) -> bool:
        """Whether the workspace `name` holds nothing but what the commits `landed` or the forge's `main` hold.

        Its files as they are on disk are read into its `@` first, which then
        has to be empty, and to stand on one of those commits or below it. A
        commit of `landed` that the store does not hold is passed over.
        """
        ...

    def forget(self, name: str) -> None: ...


@dataclass(frozen=True)
class Tip:
    """What a bookmark names: a commit, and the change it is a version of."""

    commit: str
    change: str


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

    def tips(self) -> dict[str, Tip]:
        named = 'name ++ " " ++ normal_target.commit_id() ++ " " ++ normal_target.change_id() ++ "\n"'
        listed = self._run('bookmark', 'list', '-T', f'if(!remote && normal_target, {named})')
        return {name: Tip(commit, change) for name, commit, change in map(str.split, listed.splitlines())}

    def fetched(self, branch: str) -> str | None:
        return self.commit(f'{_symbol(branch)}@origin')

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

    def between(self, base: str, tip: str) -> list[str]:
        return self._run('log', '-r', f'{base}..{tip}-', '--no-graph', '-T', 'commit_id ++ "\n"').split()

    def _changes(self, revset: str) -> dict[str, str]:
        listed = self._run('log', '-r', revset, '--no-graph', '-T', 'commit_id ++ " " ++ change_id ++ "\n"')
        return dict(line.split() for line in listed.splitlines())

    def changes(self, commit: str, start: str | None = None) -> dict[str, str]:
        return self._changes(f'{start or "main@origin"}..{commit}')

    def foreign(self, head: str, reported: str, start: str | None) -> set[str]:
        below = {commit: change for commit, change in self.changes(head).items() if commit != head}
        own = set(self.changes(reported, start).values())
        # By commit id, since a change id names no commit that was rewritten here and is still what the forge holds.
        branches = 'remote_bookmarks(remote=origin)'
        pushed = self._changes(f'main@origin..{branches}')
        mine = '(' + ('|'.join(commit for commit, change in pushed.items() if change in own) or 'none()') + ')'
        others = f'main@origin..({branches} ~ {mine}::) | {mine}::{branches}'
        known = set(self._changes(f'{others} | {self.fork(reported) or "main@origin"}..main@origin').values())
        if start is not None:
            known |= set(self.changes(start).values())
        return {commit for commit, change in below.items() if change in known - own}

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

    def rebase_of(self, reported: str, head: str, start: str | None, onto: str) -> bool:
        reported_fork, head_fork = self.fork(reported), self.fork(head)
        if reported_fork is None or head_fork is None or not self.contains(head_fork, reported_fork):
            return False
        try:
            merged, conflicts = self._merged(start or reported_fork, onto, reported)
            tree = self._run('rev-parse', f'{head}^{{tree}}', program='git')
        except ForgeError:
            return False
        return not conflicts and merged == tree.strip()

    def rebase(self, branch: str, tip: str, count: int, onto: str) -> None:
        _ = self._run('rebase', '-s', f'roots(ancestors({_symbol(branch)} & {tip}, {count}))', '-d', onto)

    def renew(self, branch: str, tip: str) -> None:
        _ = self._run('metaedit', '--force-rewrite', '-r', f'{_symbol(branch)} & {tip}')

    def conflicted(self, commit: str) -> bool:
        revset = f'main@origin..{commit}'
        return 'conflict' in self._run('log', '-r', revset, '--no-graph', '-T', 'if(conflict, "conflict\\n")')

    def push(self, branches: Collection[str]) -> None:
        _ = self._run('git', 'push', *(flag for branch in branches for flag in ('--bookmark', branch)))

    def workspaces(self) -> list[str]:
        return hooks.Jj(self.root).workspaces()

    def workspace_root(self, name: str) -> Path:
        return Path(self._run('workspace', 'root', '--name', name).strip())

    def holds_only(self, name: str, landed: Collection[str]) -> bool:
        root = self.workspace_root(name)
        there = replace(self, root=root) if root.is_dir() else self
        if there is not self:
            # A rebase made in another workspace leaves this one stale. Bringing it up to date snapshots its files
            # first, and an edit among them leaves the `@` it was made in divergent.
            _ = there._run('workspace', 'update-stale')
        working, stands = f'{_symbol(name)}@', '|'.join([f'::present({commit})' for commit in landed])
        clean = f'{working} & empty() ~ divergent() ~ ({working}- ~ (::present(main@origin)|{stands or "none()"}))+'
        return bool(there._run('log', '-r', clean, '--no-graph', '-T', 'commit_id'))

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


def _landed_on(forge: MergeForge, repository: Repository, number: int, landing: Landing) -> Landing:
    """`landing` of pull request `number`, on the commit it landed on itself.

    In a train that is the head of the pull request below it, and otherwise
    the base the forge gives.
    """
    for commit in repository.between(landing.base, landing.tip):
        if forge.headed(commit) not in (None, number):
            return replace(landing, base=commit)
    return landing


def starts_after(
    forge: MergeForge, repository: Repository, commit: str, beneath: Mapping[int, str] | None = None
) -> str | None:
    """The head `commit` is stacked on, after which its branch's own commits begin; None where nothing says it is.

    That is the nearest commit below it that is a head in `beneath`, the
    reported head of each pull request that lands under it in one train, or
    that a review of a merged pull request read. The lower pull request may
    have been rebased, folded and merged since, and its branch deleted, and
    what still names the head it had is its reviews: a review comment names
    the head it read (dispatch.md §3). What that pull request put on `main`
    has to be that commit's change (`Repository.carries`).

    It raises `StackUntold` where the lower pull request changed after
    `commit` was built on it: that comparison fails, or a commit below
    `commit` is of a pull request in `beneath`, by a review of it or by its
    change id, and is not the head that one lands at. Nothing then says where
    the branch's own commits begin, and rebased whole it could land again what
    the lower one dropped.
    """
    below, main = repository.below(commit), repository.commit('main@origin')
    if not below or main is None:
        return None
    since = repository.forked_at(commit)
    log.info(
        "looking for a pull request %s is stacked on: listing the pull requests' comments since %s "
        '(usually a few seconds)',
        commit[:12],
        since.date(),
    )
    discussed = forge.discussed(since)
    in_train = beneath or {}
    versions = repository.changes(commit)
    changing = {number: set(repository.changes(head).values()) for number, head in in_train.items()}

    def reads(number: int, head: str) -> bool:
        return any(_read(c.body, head) for c in forge.pull_request(number).comments if c.mine)

    def under(commits: list[str], landed: str) -> str | None:
        for index, head in enumerate(commits):
            if head in in_train.values():
                return head
            other: list[int] = []
            earlier: list[int] = []
            for number in sorted({number for number, body in discussed if _read(body, head)}):
                if number in in_train:
                    earlier += [number] if reads(number, head) else []
                    continue
                landing = forge.landing(number)
                if landing is None or not repository.contains(landed, landing.tip) or not reads(number, head):
                    continue
                landing = _landed_on(forge, repository, number, landing)
                # The lower pull request may be stacked itself, on one that landed before it.
                start = under(commits[index + 1 :], landing.tip) or repository.fork(head)
                if start is not None and repository.carries(landing, head, start):
                    log.info('%s, below %s, landed with #%d as %s', head[:12], commit[:12], number, landing.tip[:12])
                    return head
                other.append(number)
            if other:
                raise StackUntold(
                    f'{commit} is built on {head}, which a review of the merged {", ".join(f"#{n}" for n in other)} '
                    'read, and what landed on main is another change than it, so nothing says where the commits of '
                    'its own begin: it goes back to the agent that opened it, to be rebased onto main as a fix cycle '
                    '(§2 rule 4)'
                )
            earlier = earlier or [number for number, changes in changing.items() if versions.get(head) in changes]
            if earlier:
                lower = earlier[0]
                raise StackUntold(
                    f'{commit} is built on {head}, a commit of #{lower} that is not the head it lands at, '
                    f'{in_train[lower]}, so nothing says where the commits of its own begin: it goes back to the '
                    f'agent that opened it, to be rebased onto the head of #{lower} as a fix cycle (§2 rule 4)'
                )
        return None

    return under(below, main)


@dataclass(frozen=True)
class Own:
    """The commits of its own a branch has at a head, which are its last `count`."""

    count: int
    #: The commit they stand on.
    on: str


def _as_it_was(repository: Repository, start: str, commit: str) -> bool:
    """Whether `commit` makes the change that `start` does, where it has the change id of a commit of that pull request.

    Both are read from where that pull request's commits begin under them. A
    path the change conflicts in there was resolved by hand, and is compared
    with nothing.
    """
    changes = set(repository.changes(start).values())
    versions, fork = repository.changes(commit), repository.fork(start)
    if commit == start or versions.get(commit) not in changes:
        return True
    base = next((c for c in repository.below(commit) if versions[c] not in changes), repository.fork(commit))
    if fork is None or base is None:
        return False
    return repository.carries(Landing(base=base, tip=commit), start, fork)


def own_commits(repository: Repository, reported: str, start: str | None, head: str) -> Own | None:
    """The commits at `head` that make `reported`'s change since `start`, and nothing else; None where none do.

    `start` is what `starts_after` says of `reported`. The commits they stand
    on are other branches', every one (`Repository.foreign`), down to where
    `head` leaves `main`. Where the one they stand on is known by the change
    id of a commit under `start`, it has to make that pull request's change.
    """
    fork = repository.fork(head)
    if fork is None or repository.commit(reported) is None:
        return None
    below = repository.below(head)
    if head == reported:
        on = start or fork
        return Own([*below, fork].index(on) + 1, on)
    foreign = repository.foreign(head, reported, start)
    count = next((place for place, commit in enumerate(below) if commit in foreign), len(below))
    on = below[count] if count < len(below) else fork
    if start is not None and not _as_it_was(repository, start, on):
        return None
    if not set(below[count:]) <= foreign or not repository.rebase_of(reported, head, start, on):
        return None
    return Own(count + 1, on)


def not_landing(pull: PullRequest) -> str | None:
    """Why `pull` may not land as it stands on the forge, whatever its head; None where it may.

    The forge refuses its own merge of a closed pull request and of a draft,
    and a move of `main` it is asked for by commit says nothing of either.
    """
    if pull.state == MERGED:
        return f'#{pull.number} is merged already'
    if pull.state != 'OPEN':
        return f'#{pull.number} is closed without a merge'
    if pull.draft:
        return f'#{pull.number} is a draft, which is not to merge'
    if pull.into != MAIN:
        return f'#{pull.number} asks to merge into {pull.into}, where no required check runs, and not into {MAIN}'
    return None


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
    """The issues the merge closes: each the description closes, and the dispatch's own where its front says so."""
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

    #: What was asked, and, of a pull request merged already, what its ready record adds.
    asked: Asked
    pull: PullRequest
    dispatch: Dispatched
    #: The reported head, or the dispatcher's rebase of it the forge holds.
    head: str
    refusals: tuple[Refusal, ...]


def check(
    forge: MergeForge, repository: Repository, asked: Asked, session: str, beneath: Mapping[int, str] | None = None
) -> Checked:
    """The pull request, its dispatch, and every precondition its merge fails. Raises `PullUnreadable`.

    `beneath` is the reported head of each pull request that lands under it in one train.

    Of a pull request merged already, any session may ask where the latest ready
    record is by a holder of the dispatch (`Dispatched.holders`), and what
    remains and the operator's word are that record's where `asked` gives none.
    It has merged by then, so the record's head is compared with nothing. Where
    no such record stands, as after a merge by hand, the session has to be a
    holder. The dispatch's front matter then carries the `closes` its
    description's ledger line says. The merge held that line to the record of
    the dispatch that opened it, and nothing on the ledger says which of the
    ended dispatches that was: one abandoned on the same branch reads the same,
    and its `closes` can differ.
    """
    number, reported = asked.number, asked.reported
    log.info('reading #%d', number)
    pull = forge.pull_request(number)
    merged = pull.state == MERGED
    dispatch = dispatched(forge, pull, ended=merged)
    refusals: list[Refusal] = []
    unfit = not_landing(pull)
    if unfit is not None and not merged:
        refusals.append(Refusal(Precondition.CLOSED, unfit))
    holders = dispatch.holders if merged else {dispatch.opener.live.session}
    stands = ready.latest(dispatch.issue.number, forge.comments(dispatch.issue.number), number) if merged else None
    if stands is not None and stands.session in holders:
        asked = asked.filled(stands)
    elif session in holders:
        # Without a record of a holder's, what landed is what the forge says did.
        asked = replace(asked, reported=pull.head) if merged else asked
    else:
        held = ' and '.join(sorted(holders))
        alone = ', and no ready record of it lets another close its pull request out' if merged else ''
        refusals.append(
            Refusal(Precondition.NOT_HELD, f'#{dispatch.issue.number} is claimed by dispatcher session {held}{alone}')
        )
    if merged:
        closes = dispatch.issue.number in {int(n) for n in ledger.CLOSES.findall(pull.body)}
        dispatch = replace(dispatch, front=replace(dispatch.front, closes=closes))
    closes = dispatch.front.closes
    if closes is None:
        refusals.append(
            Refusal(Precondition.DESCRIPTION, f'the record of #{dispatch.issue.number} says nothing of `closes`')
        )
    if closes is False and not (asked.remains and asked.remains.strip()):
        refusals.append(
            Refusal(
                Precondition.REMAINS,
                f'the merge leaves #{dispatch.issue.number} open, and its comment says what remains: '
                "pass `--remains '<what remains>'`",
            )
        )
    if merged:
        return Checked(asked, pull, dispatch, pull.head, tuple(refusals))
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
            f"#{number}'s head on the forge is {pull.head}, neither the reported {reported} nor a rebase of it "
            "onto main or onto another pull request's branch: someone else moved the branch (§2 rule 8), and the "
            "forge's timeline names when"
        )
        try:
            rebased = own_commits(repository, reported, starts_after(forge, repository, reported, beneath), pull.head)
        except StackUntold as exc:
            rebased, moved = None, f"#{number}'s head on the forge is {pull.head}, not the reported {reported}: {exc}"
        if rebased is not None:
            log.info(
                "#%d's head %s is this checkout's rebase of the reported %s", number, pull.head[:12], reported[:12]
            )
        else:
            refusals.append(Refusal(Precondition.HEAD, moved))
    review = _review(dispatch, pull, reported)
    if review is not None:
        refusals.append(review)
    return Checked(asked, pull, dispatch, pull.head, tuple(refusals))


def refused_late(number: int, *refusals: Refusal) -> Stopped:
    """The stop on a precondition found failing after `check`, saying each refusal.

    A claim made since is refused as `check` would refuse it now. A stacked
    branch whose start nothing says is one `check` refuses only where the
    forge's head is not the reported one.
    """
    return Stopped(f'#{number} is refused after its check: {"; ".join(map(str, refusals))}')


def refuse_claimed_since(forge: MergeForge, pull: PullRequest, front: FrontMatter, stands: Ready) -> None:
    """Read the issues the merge closes again, and raise `Stopped` on what `check` would now refuse the merge for.

    That is a live dispatch the merge does not end, or records that do not
    read, on an issue it closes (`_standing`). So is what voids the ready
    record `stands` that the merge lands from: the pull request's own dispatch
    ended since, by `dispatch abandon`, or gone to another session, and a
    later record of the pull request. `front` is the front matter
    the merge was checked under, and the pull request's own issue and those
    it closes are all that is read, so that little can land after it.
    """
    log.info('reading again what is live on the issues #%d closes (usually a few seconds)', pull.number)
    try:
        dispatch = replace(dispatched(forge, pull, on=front.issue), front=front)
    except PullUnreadable as exc:
        raise Stopped(str(exc)) from exc
    holder = dispatch.opener.live.session
    if holder != stands.session:
        raise refused_late(
            pull.number, Refusal(Precondition.NOT_HELD, f'#{front.issue} is claimed by dispatcher session {holder}')
        )
    try:
        latest = ready.latest(front.issue, forge.comments(front.issue), pull.number)
    except RecordUnreadable as exc:
        raise Stopped(str(exc)) from exc
    if latest != stands:
        raise Stopped(
            f'another ready record of #{pull.number} was posted on #{front.issue} since this merge posted its own, '
            'and the latest one counts'
        )
    standing = _standing(forge, pull, dispatch)
    if standing:
        raise refused_late(pull.number, *(_refusal(pull, dispatch, s) for s in standing))


def _under_workspaces(root: Path) -> bool:
    return root.parent.name == 'workspaces' and root.parent.parent.name == '.claude'


def to_end(dispatch: Dispatched) -> tuple[record.Name, ...]:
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
    asked: Asked,
    waiver: Waiver | None = None,
    *,
    built: products.Products,
) -> None:
    """End the dispatches of a merged pull request, making each write that is not made already.

    `asked` is what the pull request landed by: its reviewed head and what
    remains of its issue. `front` is the front matter `check` returned, which
    says whether the merge closes the issue. The dispatches are read here, and
    once more after the `end` record, so one claimed since the check that the
    merge does not end keeps the label on, its workspace standing and its
    issue open, whichever of the two readings finds it. Raises
    `PullUnreadable` where a record posted since does not read, with the label
    left on.

    The steps: each issue the merge closes (`_closing`) closed where the
    merge left it open, except one a live dispatch the merge does not end
    stands on or whose records do not read (`_standing`); or the comment on
    what remains; the `end` record naming the dispatches it ends, and quoting
    `waiver`; each issue excepted above, as the second reading finds them,
    reopened where the description's keyword or this close-out closed it; and
    last on the forge the claim label, once no dispatch on the issue is live.
    What this machine has of each dispatch that it ends and no live dispatch
    names goes after that (`_remove`).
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
        merged = f'{pull.url} merged, and leaves this issue open.'
        if not said(forge, number, merged):
            log.info('commenting on #%d what remains', number)
            forge.comment(number, f'{merged} {REMAINS} {asked.remains}')
    ending = to_end(dispatch)
    if ending:
        log.info('posting the end record on #%d for %s', number, '; '.join(map(str, ending)))
        forge.comment(number, Record(event=Event.END, session=session, waiver=waiver, ends=ending).render())
    last = replace(dispatched(forge, pull, ended=True, on=number), front=front)
    for left in _standing(forge, pull, last):
        if not forge.issue(left.issue).open:
            log.warning('reopening #%d, which is closed: %s', left.issue, _why(left))
            forge.reopen(left.issue, f'Reopened at the merge of {pull.url}: {_why(left)}.')
    if last.live:
        log.info('leaving `%s` on #%d, where %d dispatches stay live', ledger.CLAIMED, number, len(last.live))
    elif ledger.claimed(last.issue):
        forge.relabel(number, remove=[ledger.CLAIMED])
    kept = {d.name.workspace for d in last.live}
    names = dict.fromkeys(d.name.workspace for d in dispatch.ending if d.name.workspace not in kept)
    standing_here = repository.workspaces()
    for name in names:
        if name is not None:
            _remove(repository, built, name, (asked.reported, pull.head), standing=name in standing_here)


def _remove(
    repository: Repository, built: products.Products, name: str, landed: Collection[str], *, standing: bool
) -> None:
    """Remove the ended dispatch's workspace `name` and its directory under `built`'s root, where this machine has them.

    `standing` says whether `repository` has the workspace. One that holds
    more than the commits `landed` and `main` (`Repository.holds_only`)
    is left with its directory, and so is one that cannot be read. A directory
    that cannot be removed is left with a warning, and the workspace goes all
    the same. Of a workspace that is forgotten already, by a run that stopped
    there, what is left on disk goes.
    """
    root = repository.workspace_root(name) if standing else repository.root / '.claude' / 'workspaces' / name
    if standing:
        try:
            unlanded = None if repository.holds_only(name, landed) else 'it holds what has not landed'
        except ForgeError as exc:
            unlanded = f'what it holds does not read: {exc}'
        if unlanded is not None:
            log.warning('left the workspace %s standing, at %s, with its directory: %s', name, root, unlanded)
            return
    try:
        built.remove(name)
    except products.NameRefused as exc:
        log.warning('left the workspace %s and its directory standing: %s', name, exc)
        return
    except products.NotRemoved as exc:
        log.warning('%s', exc)
    if standing:
        if root.resolve() == repository.root.resolve() or not _under_workspaces(root):
            log.warning(
                'left the workspace %s standing: %s is the checkout this runs in, or not a workspace', name, root
            )
            return
        log.info('forgetting the workspace %s', name)
        repository.forget(name)
    products.remove(root, f'the workspace {name}')
