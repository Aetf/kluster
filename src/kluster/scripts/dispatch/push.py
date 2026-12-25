"""`dispatch push`: one round of a branch's work, sent to the forge.

What is pushed is `@-`, and only where `@` is empty, so work left in `@` is
never taken for work that was sent. The branch is created on its first round
and moved on every later one, which of the two being read off the forge.

**No push takes work off the forge unasked.** The new head stands on the
branch's bookmark, which `jj` carries along when it rewrites the commit under
it, so a bookmark the work is not on means work beside the branch. A move
that is not forward is then held against what the forge's branch has:

-   **The files** settle it where they can. What the branch had, brought onto
    the `main` the new head stands on, is a tree `git merge-tree` writes; a
    head with that same tree lost nothing, however its commits were cut.
-   **The commits** are read where the files differ. One whose change the new
    head has, or that `jj` recorded as folded into one it has, was rewritten.
    Any other is gone, and the push is refused unless its loss is asked for.

What neither says is whether a line that left a rewritten commit was meant to
leave. The files that differ are named then, with the command that shows how.

What `jj` refuses to push in words of its own, a commit without a description
or with a conflict, is left to those words.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from kluster.lib import Refused

from .forge import MAIN, run_local
from .merge import AS_GIT_SHIPS

log = logging.getLogger(__name__)

#: The remote that is the forge.
REMOTE = 'origin'
#: How long one `jj` or `git` command may take; a push and a reading of the forge's branch are network work.
TIMEOUT = 300


@dataclass(frozen=True)
class Bookmark:
    """Where a bookmark points, here or on the forge as this repository last saw it: None where it is conflicted."""

    target: str | None
    tracked: bool


@dataclass(frozen=True)
class Checkout:
    """The workspace at `root`, through the `jj` and `git` on `PATH`.

    `git` is pointed at the repository every workspace shares, so it answers
    alike in a workspace that is a git worktree and in one that is not.
    """

    root: Path

    def jj(self, *args: str) -> str:
        return run_local(['jj', '--color=never', *args], self.root, timeout=TIMEOUT)

    def git(self, *args: str, answers: Collection[int] = (0,)) -> str:
        store = self.jj('git', 'root').strip()
        return run_local(['git', '--git-dir', store, *args], self.root, timeout=TIMEOUT, answers=answers)

    @property
    def primary(self) -> bool:
        """Whether this is the workspace that holds the repository, which the others only point at."""
        return (self.root / '.jj' / 'repo').is_dir()

    def commits(self, revset: str, template: str = 'commit_id') -> list[str]:
        """The commits of `revset`, newest first, each as `template` has it."""
        return self.jj('log', '--no-graph', '-r', revset, '-T', f'{template} ++ "\\n"').splitlines()

    def bookmarks(self, branch: str) -> dict[str, Bookmark]:
        """The bookmark `branch` under the name of each remote that has it, and under '' the local one."""
        template = 'remote ++ "\\t" ++ tracked ++ "\\t" ++ if(normal_target, normal_target.commit_id()) ++ "\\n"'
        listed = self.jj('bookmark', 'list', '--all-remotes', _exact(branch), '-T', f'if(present, {template})')
        return {
            remote: Bookmark(target=target or None, tracked=tracked == 'true')
            for remote, tracked, target in (line.split('\t') for line in listed.splitlines())
        }

    def on_forge(self, branch: str) -> str | None:
        """The commit the forge's `branch` holds now; None where it has no such branch."""
        listed = self.git('ls-remote', REMOTE, f'refs/heads/{branch}').split()
        return listed[0] if listed else None

    def pushed_elsewhere(self, branch: str) -> list[str]:
        """The other workspaces standing that pushed `branch`, where this one never did.

        The primary is left out: a dispatcher pushes there for a branch that
        is a builder's all the same.
        """
        listed = self.jj(
            'workspace', 'list', '-T', 'if(target.current_working_copy(), "@", "-") ++ name ++ "\\t" ++ root ++ "\\n"'
        )
        roots = dict(line.split('\t') for line in listed.splitlines())
        this = next(name[1:] for name in roots if name.startswith('@'))
        others = {name[1:] for name, root in roots.items() if not Checkout(Path(root)).primary} - {this}
        pushes = self.jj(
            'op', 'log', '--no-graph', '-T', 'workspace_name ++ "\\t" ++ description.first_line() ++ "\\n"'
        )
        by = {
            workspace.removesuffix('@')
            for workspace, _, did in (line.partition('\t') for line in pushes.splitlines())
            if did == f'push bookmark {branch} to git remote {REMOTE}'
        }
        return [] if this in by else sorted(by & others)


def _exact(name: str) -> str:
    """The `jj` string pattern that matches `name` and nothing else."""
    return f'exact:{json.dumps(name)}'


def _work(checkout: Checkout) -> str:
    """The commit a push carries: `@-`, where `@` is empty and `@-` is work `main` lacks."""
    if not checkout.commits('@ & empty()'):
        raise Refused('`@` holds changes, and what is pushed is `@-`: describe the work, run `jj new`, and push again')
    parents = checkout.commits('@-')
    if len(parents) != 1:
        raise Refused(f'`@` has {len(parents)} parents, and a branch has one head: `jj new <the head>`, and push again')
    if not checkout.commits(f'@- ~ ::{MAIN}'):
        raise Refused(
            f'`@-` is on `{MAIN}` already, so there is no work here to push: `jj log` shows where the work is'
        )
    if not checkout.commits('@- ~ empty()'):
        raise Refused(
            "`@-` is empty, so the work is below it or was never made: `jj abandon '@- & empty()'` takes the empty "
            'commit away, and then push again'
        )
    return parents[0]


@dataclass(frozen=True)
class Move:
    """What a push that is not forward does to the forge's branch."""

    #: The move in words, a clause without its full stop.
    what: str
    #: The commits of the forge's branch that are in the new head neither as they were nor rewritten, oldest first,
    #: each by its id and its subject; none where the files show that nothing was lost.
    lost: tuple[tuple[str, str], ...]


def moved(checkout: Checkout, there: str, work: str) -> Move:
    """How `work` stands to the forge's `there`, which is not under it."""
    old, new = (checkout.commits(f'heads(::{MAIN} & ::{head})')[0] for head in (there, work))
    # The merge exits 1 where it conflicts, and names the files it conflicts in below the tree.
    merged = checkout.git(
        *AS_GIT_SHIPS, 'merge-tree', '--write-tree', '--name-only', '--no-messages', new, there, answers=(0, 1)
    )
    kept, *conflicts = merged.splitlines()
    differs = checkout.git('diff', '--no-renames', '--name-only', kept, work).splitlines()
    held, holds = (len(checkout.commits(f'::{head} ~ ::{MAIN}')) for head in (there, work))
    cut = f'{holds} commit{"s" * (holds != 1)} where the forge had {held}'
    onto = f'from `{MAIN}` at {old[:12]} to {new[:12]}'
    if not differs:
        if old == new:
            return Move(f'a fold that lost nothing: {cut}, and every file as it was', ())
        return Move(f"a rebase that lost nothing, {onto}: {cut}, and no file differs but by `{MAIN}`'s own changes", ())
    changes = set(checkout.commits(f'::{work} ~ ::{there}', 'change_id'))
    own = f'::{work} ~ ::{there} ~ ::{MAIN}'
    folded = set(checkout.jj('evolog', '--no-graph', '-r', own, '-T', 'commit.commit_id() ++ "\\n"').splitlines())
    gone = checkout.commits(
        f'::{there} ~ ::{work} ~ ::{MAIN}', 'commit_id ++ "\\t" ++ change_id ++ "\\t" ++ description.first_line()'
    )
    lost = [
        (commit, subject)
        for commit, change, subject in (line.split('\t', 2) for line in reversed(gone))
        if change not in changes and commit not in folded
    ]
    return Move(
        (f"a rebase {onto}, with more than `{MAIN}`'s own changes" if old != new else 'a rewrite that changed files')
        + f': {cut}. Not as the forge had them: {", ".join(differs)}'
        + (f" (`{MAIN}`'s changes conflict with the branch's in {', '.join(conflicts)})" if conflicts else '')
        + f'. Whether that was meant, this cannot tell: `git diff {kept[:12]} {work[:12]}` shows it',
        tuple(lost),
    )


def _later(checkout: Checkout, branch: str, there: str, work: str, here: Bookmark | None, *, drop: bool) -> str:
    """What moving the forge's `branch` from `there` to `work` is, refused where it is no round of this branch."""
    if there == work:
        raise Refused(f'nothing to push: the forge has `{branch}` at {work}, which is `@-`')
    if here is not None and here.target is None:
        raise Refused(
            f'the bookmark `{branch}` points at two commits, one moved here and one that a fetch brought: '
            f'`jj bookmark list {branch}` names them, and the dispatcher settles which it is'
        )
    if here is not None and not checkout.commits(f'{here.target}:: & {work}'):
        raise Refused(
            f"`@-` is not on `{branch}`: `jj rebase -s 'roots(::@ ~ ::bookmarks())' -d {branch}` puts the work here "
            'onto it. Where the branch is not the one this work belongs to, the work takes a name of its own'
        )
    others = checkout.pushed_elsewhere(branch)
    if others:
        raise Refused(
            f'`{branch}` was pushed from the workspace {" and ".join(others)}, which stands, and never from this one: '
            'the branch is the work of that dispatch, and this work takes a name of its own. Where this dispatch took '
            'the branch over, the dispatcher ends the other workspace first (dispatch.md §1.2)'
        )
    if checkout.commits(f'{there} & ::{work}'):
        added = len(checkout.commits(f'{there}..{work}'))
        return f'forward from {there[:12]} by {added} commit{"s" * (added != 1)}'
    move = moved(checkout, there, work)
    lost = '; '.join(f'{commit[:12]} "{subject}"' for commit, subject in move.lost)
    if move.lost and not drop:
        raise Refused(
            f'this takes work off the forge: `{branch}` has {lost} there, which `@-` neither holds nor was made from. '
            f'`jj duplicate {" ".join(commit[:12] for commit, _ in move.lost)} -A @-` puts it back on top of the work; '
            f'`dispatch push {branch} --drop` pushes without it, where it was meant to go'
        )
    return f'not forward from {there}: {move.what}' + (f'. Dropped, as asked: {lost}' if lost else '')


def push(root: Path, branch: str, *, drop: bool = False) -> str:
    """Send the work in the workspace at `root` to the forge's `branch`; the full SHA of its head there.

    `drop` lets a commit the forge's branch has leave it. Raises `Refused`,
    with the forge's branch where it was, for anything that is not one more
    round of this branch.
    """
    checkout = Checkout(root)
    if branch == MAIN:
        raise Refused(f'`{MAIN}` moves by a landing alone (dispatch.md §2.1); the work takes a branch of its own')
    if checkout.primary:
        raise Refused(
            f"{root} is the primary, whose `@` is the operator's: a branch is pushed from the workspace its work is in "
            '(dispatch.md §1.2)'
        )
    work = _work(checkout)
    log.info('asking the forge where `%s` is', branch)
    there = checkout.on_forge(branch)
    seen = checkout.bookmarks(branch)
    here, recorded = seen.get(''), seen.get(REMOTE)
    if there is None:
        if recorded is not None and recorded.tracked:
            raise Refused(
                f'the forge had `{branch}` at {recorded.target} and has it no longer, as after a landing: nothing more '
                'goes on it, and the dispatcher says where this work goes'
            )
        if here is not None:
            raise Refused(
                f'the bookmark `{branch}` stands here at {here.target}, and the forge has no such branch: another '
                f"agent's name, and the work takes another, or one set by hand, which `jj bookmark forget {branch}` "
                'takes away'
            )
        count = len(checkout.commits(f'::{work} ~ ::{MAIN}'))
        what = f'its first round, {count} commit{"s" * (count != 1)}'
        log.info('pushing `%s`: %s', branch, what)
        _ = checkout.jj('git', 'push', '--remote', REMOTE, '--named', f'{branch}={work}')
    else:
        if recorded is None or not recorded.tracked:
            raise Refused(
                f'the forge has a `{branch}` that this repository does not track, so another agent or another machine '
                'pushed it, and the work takes another name'
            )
        if recorded.target != there:
            raise Refused(
                f'the forge has `{branch}` at {there}, and this repository last saw it at {recorded.target}: it was '
                "pushed from elsewhere, and the dispatcher's fetch brings that here"
            )
        what = _later(checkout, branch, there, work, here, drop=drop)
        log.info('pushing `%s`: %s', branch, what)
        if here is None or here.target != work:
            _ = checkout.jj('bookmark', 'set', branch, '-r', work)
        _ = checkout.jj('git', 'push', '--remote', REMOTE, '--bookmark', _exact(branch))
    now = checkout.on_forge(branch)
    if now != work:
        raise Refused(f'`jj git push` ended well, and the forge has `{branch}` at {now} rather than at {work}')
    return work
