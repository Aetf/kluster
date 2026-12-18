"""A dispatch's directory off its checkout, named by its workspace, and its removal (dispatch.md §1.2).

Every dispatch of the project keeps what it puts off its checkout in one
directory of its own, `<root>/<workspace>/`: uv's environment at `venv/`,
pytest's basetemp at `pytest/`, and a clone of another repository beside
them. Nothing else writes under the root, so every directory there is a
dispatch's, and it is live exactly while the ledger names a live dispatch
by that workspace.

A test can leave a directory without its owner's permission, which a plain
recursive removal cannot empty; `remove` gives the owner's permission back
on every directory first, which needs no privilege over a tree the
operator owns.
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

#: The root every dispatch's directory lives under, as `<workspace>/`.
ROOT = Path('/var/lib/build/kluster/dispatch')


class NameRefused(ValueError):
    """A workspace name that is not one path segment, which names no directory under the root."""


@dataclass(frozen=True)
class Products:
    """Where the dispatches' directories live."""

    root: Path = ROOT

    def of(self, workspace: str) -> Path:
        """The directory of the dispatch in `workspace`. Raises `NameRefused`.

        A workspace's name is the last element of its path, so one path
        segment: a name with a separator, a NUL, or that is empty, `.` or
        `..`, would name a directory other than its own, and is refused.
        """
        if not workspace or workspace in {'.', '..'} or '/' in workspace or '\0' in workspace:
            raise NameRefused(f'{workspace!r} is not a workspace name, which is one path segment')
        return self.root / workspace

    def found(self) -> Iterator[Path]:
        """Every directory under the root, each a dispatch's; none where the root does not exist."""
        if self.root.is_dir():
            yield from sorted(p for p in self.root.iterdir() if p.is_dir() and not p.is_symlink())


def by_hand(path: Path) -> str:
    """The command that removes the tree at `path` as `remove` does: its owner's permission back, then the tree."""
    return f'chmod -R u+rwX {shlex.quote(str(path))} && rm -rf {shlex.quote(str(path))}'


def _writable(top: Path) -> None:
    """Give every directory under `top`, `top` included, its owner's read, write and search permission."""
    top.chmod(stat.S_IMODE(top.lstat().st_mode) | stat.S_IRWXU)
    for parent, directories, _ in os.walk(top):
        for name in directories:
            path = Path(parent, name)
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                path.chmod(stat.S_IMODE(mode) | stat.S_IRWXU)


def remove(path: Path, what: str) -> None:
    """Remove the tree at `path`, `what` naming it in the log, which says so before it starts.

    A directory left without its owner's permission is given it back first.
    A path that does not exist is left as it is, so a removal that stopped
    part way is finished by running it again.
    """
    if not os.path.lexists(path):
        return
    log.info('removing %s, %s', path, what)
    if path.is_symlink() or not path.is_dir():
        path.unlink()
        return
    _writable(path)
    shutil.rmtree(path)
