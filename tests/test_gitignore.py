"""`.gitignore` keeps a session's scratch under `.claude/` out and lets the tracked `.claude/` paths through.

Either failure is silent: scratch that is not ignored is a repository path the
next `jj` command snapshots into the change, and a tracked path that is
ignored drops out of every new checkout (AGENTS.md).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import process_sessions
import pytest

ROOT = Path(__file__).parent.parent


#: Scratch an agent or tool writes under `.claude/`, which `.gitignore` must keep out.
SCRATCH = (
    '.claude/workspaces/x/.claude/agents/a.md',
    '.claude/workspaces/x/CLAUDE.md',
    '.claude/worktrees/w/f',
    '.claude/ltex.json',
    '.claude/mutation/orig',
    '.claude/settings.local.json',
)
#: What the repository tracks under `.claude/`, which `.gitignore` must let through.
TRACKED = (
    '.claude/agents/kluster-builder.md',
    '.claude/settings.json',
)


@pytest.mark.parametrize('path', SCRATCH + TRACKED)
def test_gitignore_keeps_scratch_out_and_lets_the_tracked_paths_through(tmp_path: Path, path: str) -> None:
    """Evaluated in a repository of its own, so no enclosing checkout answers instead.

    From a workspace that is no git worktree, git walks up to the primary
    checkout and re-roots every path (framework/dispatch.md §1.2), and in any
    checkout the repository's `info/exclude` answers beside `.gitignore`; a
    fresh repository holding only `.gitignore` has no parent to walk up to,
    and its `info/exclude` holds no pattern. No global or system git
    configuration is read either, since a user's own excludes file would
    answer beside this one.
    """
    env = {
        'PATH': os.environ['PATH'],
        'HOME': str(tmp_path),
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
    }
    process_sessions.run(['git', 'init', '-q', str(tmp_path)], env=env, check=True, timeout=60)
    shutil.copy(ROOT / '.gitignore', tmp_path / '.gitignore')
    (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / path).touch()

    completed = process_sessions.run(
        ['git', 'check-ignore', '--no-index', '-q', path], cwd=tmp_path, env=env, check=False, timeout=60
    )

    assert completed.returncode in (0, 1)
    assert (completed.returncode == 0) == (path in SCRATCH)
