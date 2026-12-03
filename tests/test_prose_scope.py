"""The prose gate leaves the generated SDKs' markdown alone, however it picks its files.

`prose` checks the markdown a change added or modified, or every markdown file
in the tree when there is no base to diff against or the change touches the
checker's machinery (framework/ci.md §3). Either way, what is under `sdks/` is
not this repository's prose: `pulumi install` writes it from the generator's
own text, as it writes the code basedpyright and ruff exclude there. The
machinery takes in the scripts that write the checker's configuration and run
it, wherever their modules live: what they write and run is what the checker
reads. Held over a scratch repository holding one authored and one generated
document, read by real git.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import cast

import process_sessions
import pytest

from kluster.scripts import ltex_config, prose

ROOT = Path(__file__).parent.parent

#: One document this repository writes and one a generator writes, each
#: present in the commit the gate reads.
AUTHORED = 'docs/notes.md'
GENERATED = 'sdks/probe/pulumi_probe/README.md'

#: Each git call's bound.
GIT_TIMEOUT = 5


def _source(module: ModuleType) -> str:
    """A module's file, as a path in the checkout."""
    assert module.__file__ is not None
    return str(PurePosixPath(Path(module.__file__).resolve().relative_to(ROOT.resolve())))


def _git_in(repo: Path) -> prose.Git:
    """Git over `repo` with none of the caller's git.

    No `GIT_*` variable of the caller's reaches git -- an inherited `GIT_DIR`
    would point it at another repository -- and neither does their global or
    system configuration, where a signing helper or an excludes file would
    decide what these cases see.
    """
    env = {
        'PATH': os.environ['PATH'],
        'HOME': str(repo.parent),
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
    }

    def git(args: Sequence[str]) -> str:
        done = process_sessions.run(['git', *args], cwd=repo, env=env, check=True, text=True, timeout=GIT_TIMEOUT)
        return cast('str', done.stdout)

    return git


def _commit(repo: Path, git: prose.Git, files: Sequence[str], message: str) -> None:
    for file in files:
        (repo / file).parent.mkdir(parents=True, exist_ok=True)
        _ = (repo / file).write_text('# A document\n')
    _ = git(['add', '.'])
    _ = git(['-c', 'user.name=probe', '-c', 'user.email=probe@example.invalid', 'commit', '-q', '-m', message])


def chosen(tmp_path: Path, *, whole_tree: bool, change: Sequence[str] = (AUTHORED, GENERATED)) -> list[str]:
    """The files the gate checks, over the whole tree or over the last commit's change, which adds `change`."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    git = _git_in(repo)
    _ = git(['init', '-q'])
    _commit(repo, git, ['README.md'], 'base')
    base = git(['rev-parse', 'HEAD']).strip()
    _commit(repo, git, change, 'change')
    return prose.chosen(git, '' if whole_tree else base)


@pytest.mark.parametrize('whole_tree', [True, False], ids=['whole tree', 'changed files'])
def test_the_gate_checks_authored_markdown_and_not_a_generated_sdks(tmp_path: Path, whole_tree: bool) -> None:
    files = chosen(tmp_path, whole_tree=whole_tree)

    assert AUTHORED in files
    assert GENERATED not in files


def test_the_tree_the_gate_skips_is_one_basedpyright_excludes(tmp_path: Path) -> None:
    """The generated SDKs are one directory, named alike wherever a check steps around them."""
    pyright = cast('dict[str, object]', tomllib.loads((ROOT / 'pyproject.toml').read_text())['tool'])['basedpyright']
    excluded = cast('dict[str, list[str]]', pyright)['exclude']

    # The tree the gate skips, as running it shows: the generated file's top
    # directory.
    assert GENERATED not in chosen(tmp_path, whole_tree=True)
    assert PurePosixPath(GENERATED).parts[0] in excluded


@pytest.mark.parametrize('module', [ltex_config, prose], ids=['ltex_config', 'prose'])
def test_a_change_to_a_script_of_the_gate_checks_every_markdown_file(tmp_path: Path, module: ModuleType) -> None:
    files = chosen(tmp_path, whole_tree=False, change=(_source(module),))

    assert 'README.md' in files
