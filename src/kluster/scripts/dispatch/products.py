"""A dispatch's directory off its checkout, named by its workspace, and its removal (dispatch.md §1.2).

Every dispatch of the project keeps what it puts off its checkout in one
directory of its own, `<root>/<workspace>/`: uv's environment at `venv/`,
pytest's basetemp at `pytest/`, and a clone of another repository beside
them. Nothing else makes a directory under the root, so every one there is a
dispatch's, and it is live exactly while the ledger names a live dispatch
by that workspace. Beside them stands `uv.toml`, by which `uv` run in any of
them holds a release to the project's own age (`hold_release_age`).

A test can leave a directory without its owner's permission, which a plain
recursive removal cannot empty; `remove` gives the owner's permission back
on every directory first, which needs no privilege over a tree the
operator owns. A container given a directory of the dispatch can leave files
there that another user owns, which the operator can neither open nor remove;
`Products.remove` empties such a dispatch's directory through a container,
whose root, over rootless podman, may remove what any container's user wrote.
"""

from __future__ import annotations

import json
import logging
import os
import shlex
import shutil
import stat
import subprocess as sp
import tempfile
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from kluster.lib.state_backend import settings

log = logging.getLogger(__name__)

#: The root every dispatch's directory lives under, as `<workspace>/`.
ROOT = Path('/var/lib/build/kluster/dispatch')

#: The image a dispatch's directory is emptied in: the rclone the state-backend
#: box runs, an Alpine image whose container starts as root and carries
#: busybox's `find`. Its pin is a constant of `kluster.lib`, so naming it reads
#: no file of a checkout.
IMAGE = settings.RCLONE_IMAGE

#: The file `uv` reads its settings from, in the working directory or the nearest one above it that holds some.
UV_SETTINGS = 'uv.toml'


class NameRefused(ValueError):
    """A workspace name that is not one path segment, which names no directory under the root."""


class NotRemoved(Exception):
    """A dispatch's directory, or part of it, is still there; the message names it, why, and the command that removes it."""


@dataclass(frozen=True)
class Products:
    """Where the dispatches' directories live, and the image a container that empties one runs."""

    root: Path = ROOT
    image: str = IMAGE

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

    def hold_release_age(self, checkout: Path) -> None:
        """Write the release age of `checkout`'s `pyproject.toml` where `uv` finds it from every dispatch's directory.

        That file's `exclude-newer` is the age's one home, and the root's
        `uv.toml` says it again only as this writes it. The file is replaced
        whole, since a `uv` that read a part of it would hold to no age.
        """
        project = tomllib.loads((checkout / 'pyproject.toml').read_text())
        # Every age `uv` takes is ASCII, which JSON and TOML write alike.
        text = f'exclude-newer = {json.dumps(project["tool"]["uv"]["exclude-newer"])}\n'
        path = self.root / UV_SETTINGS
        if path.is_file() and path.read_text() == text:
            return
        log.info('writing %s, which holds an install from a dispatch directory to the release age', path)
        self.root.mkdir(parents=True, exist_ok=True)
        # A name of this process's own, since two dispatchers may claim at once.
        with tempfile.NamedTemporaryFile('w', dir=self.root, prefix=f'.{path.name}.', delete=False) as staged:
            _ = staged.write(text)
        _ = Path(staged.name).replace(path)

    def remove(self, workspace: str) -> None:
        """Remove the directory of the dispatch in `workspace`, whatever user wrote in it. Raises `NameRefused`, `NotRemoved`.

        A container empties it only where the plain removal was refused, and
        the container is given that directory, no other and no network.
        """
        directory = self.of(workspace)
        try:
            remove(directory, f'the directory of the dispatch in the workspace {workspace}')
        except OSError as refused:
            # A container answers a refused permission alone, and podman would
            # mount what a link at the directory's own path leads to.
            if not isinstance(refused, PermissionError) or directory.is_symlink():
                raise NotRemoved(self._left(directory, str(refused))) from refused
            log.info("emptying %s as a container's root, since the plain removal was refused: %s", directory, refused)
            said = ''
            try:
                # Unbounded, as the plain removal is: how long either takes is the tree's size.
                done = sp.run(self._emptying(directory), capture_output=True, text=True, errors='replace', check=False)
                said = done.stderr.strip()
                # What says the container emptied it: busybox's `find` exits 0 past an entry it could not delete.
                directory.rmdir()
            except OSError as exc:
                why = said.splitlines()[-1] if said else exc
                raise NotRemoved(
                    self._left(directory, f'{refused}, and the container to empty it failed: {why}')
                ) from refused

    def _left(self, directory: Path, why: str) -> str:
        """What `NotRemoved` says of `directory`, left for the reason `why`."""
        return f'{directory} is left: {why}. `{self.by_hand(directory)}` removes it once that is repaired'

    def by_hand(self, directory: Path) -> str:
        """The command that removes the tree at `directory`, through a container where the plain removal is refused.

        A symbolic link there is removed as itself, with no container to
        mount what it leads to.
        """
        quoted = shlex.quote(str(directory))
        if directory.is_symlink():
            return f'rm {quoted}'
        return f'rm -rf {quoted} || ({shlex.join(self._emptying(directory))} && rmdir {quoted})'

    def _emptying(self, directory: Path) -> list[str]:
        """The `podman` command that removes everything in `directory`, which stays, being the container's mount point.

        The mount is `bind`, not podman's default `rbind`: a mount that stands
        below `directory` is no part of what the container is given.
        """
        return [
            *('podman', 'run', '--rm', '--network', 'none', '--volume', f'{directory}:/dispatch:bind'),
            *('--entrypoint', 'find', self.image, '/dispatch', '-mindepth', '1', '-delete'),
        ]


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
