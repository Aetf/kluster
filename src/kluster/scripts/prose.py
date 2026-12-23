"""`prose`: the prose gate, `ltex-cli-plus` over the markdown a change touched, one file at a time.

    mise x uv -- uv run prose [<base>]

Run from the root of a checkout. The files are the markdown the commits from
`<base>` to `HEAD` added or modified (`<base>...HEAD`, deleted files left out
since there is nothing to read), or **every** markdown file in the tree when
`<base>` is empty or names no commit, or when the change touches the gate's
machinery (`MACHINERY`). Either way the generated SDKs under `sdks/` are left
out: their markdown is their generator's text, regenerated as it was written,
so it is no more this repository's prose to reword than their code is its to
annotate -- the directory basedpyright and ruff exclude for the same reason.
No file left prints `no markdown changed` and passes.

Each file is handed to the checker alone, under the client configuration
`ltex-config` writes (`kluster.scripts.ltex_config`), because a batch large
enough stops making progress and dies at the bound instead of finishing
(framework/ci.md §3). The exit is 0 when every file passed, and otherwise the
last failing file's exit.

A checker that hangs on one file is killed at `LIMIT` and named, rather than
holding the required check pending until the step's own bound fails it without
saying which file; a file takes seconds. Findings carry their path and a kill
carries nothing, and the log group it happened inside is closed, so the two
are told apart by exit code -- `TIMED_OUT` is `timeout`'s and nothing else's
-- and a kill prints the file and the elapsed seconds on one line outside the
group, as an annotation so it also reaches the run summary.

A kill is retried once, on that file alone and under the same bound: the
checker has been seen past the bound on a file it checks in under 20 seconds,
with nothing changed (framework/ci.md §3). A retry that passes prints its own
duration, which is what tells a slow file from a stalled checker. A second kill
fails the run naming the file; any other exit, a finding or the checker
failing, is its verdict and is not retried.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from kluster.scripts import ltex_config

#: Every file, other than the prose it judges, that decides which checker runs
#: or what it is configured with: the checker's pin and lock, the word lists,
#: the scripts that write its configuration and run it, and the workflow that
#: runs them. A change to one checks every markdown file, so a bumped checker
#: or a dropped dictionary word is proven against the prose it judges rather
#: than landing for the next change to an affected file to fail on.
MACHINERY = (
    'mise.toml',
    'mise.lock',
    '.vscode/ltex.dictionary.en-US.txt',
    '.vscode/ltex.disabledRules.en-US.txt',
    'src/kluster/scripts/ltex_config.py',
    'src/kluster/scripts/prose.py',
    '.github/workflows/checks.yml',
)

#: The markdown this gate reads, as git pathspecs: every `.md` file outside
#: the generated SDKs.
MARKDOWN = ('*.md', ':(exclude)sdks/')

#: The per-file bound on the checker, in seconds; the bound and the messages
#: both read it.
LIMIT = 120

#: `timeout`'s exit when it killed the command at the bound.
TIMED_OUT = 124

#: Runs git with the given arguments in the checkout and returns its output;
#: a non-zero exit raises `CalledProcessError`.
Git = Callable[[Sequence[str]], str]

#: Checks one file, under the bound, and returns the checker's exit.
Checker = Callable[[str], int]


def git_in(checkout: Path) -> Git:
    """Git over `checkout`, its error output carried on the `CalledProcessError` it raises."""

    def git(args: Sequence[str]) -> str:
        done = subprocess.run(['git', *args], cwd=checkout, capture_output=True, text=True, check=False)
        if done.returncode != 0:
            error = subprocess.CalledProcessError(done.returncode, done.args, done.stdout, done.stderr)
            error.add_note(done.stderr)
            raise error
        return done.stdout

    return git


def names_a_commit(git: Git, base: str) -> bool:
    """Whether `base` is a revision that resolves to a commit."""
    if not base:
        return False
    try:
        _ = git(['cat-file', '-e', f'{base}^{{commit}}'])
    except subprocess.CalledProcessError:
        return False
    return True


def chosen(git: Git, base: str) -> list[str]:
    """The markdown files to check against `base`, as paths from the checkout's root."""
    if names_a_commit(git, base) and not git(['diff', '--name-only', '-z', f'{base}...HEAD', '--', *MACHINERY]):
        listed = git(['diff', '--name-only', '-z', '--diff-filter=d', f'{base}...HEAD', '--', *MARKDOWN])
    else:
        listed = git(['ls-files', '-z', '--', *MARKDOWN])
    return [file for file in listed.split('\0') if file]


def checker_under(configuration: Path) -> Checker:
    """The pinned `ltex-cli-plus` under `configuration`, killed with everything it started at `LIMIT`."""

    def check(file: str) -> int:
        command = [
            'timeout',
            str(LIMIT),
            *('mise', 'x', '--', 'ltex-cli-plus'),
            f'--client-configuration={configuration}',
            file,
        ]
        return subprocess.run(command, check=False).returncode

    return check


def check_each(files: Sequence[str], check: Checker) -> int:
    """Check each of `files` in its own log group, retrying a kill once; the exit the run ends with."""
    if not files:
        print('no markdown changed', flush=True)
        return 0

    def grouped(file: str, label: str) -> tuple[int, int]:
        print(f'::group::{file}{label}', flush=True)
        started = time.monotonic()
        code = check(file)
        print('::endgroup::', flush=True)
        return code, int(time.monotonic() - started)

    status = 0
    for file in files:
        code, elapsed = grouped(file, '')
        if code == TIMED_OUT:
            print(
                f'::warning file={file}::ltex-cli-plus timed out on {file} after {elapsed}s'
                f' (bound {LIMIT}s); retrying it once',
                flush=True,
            )
            code, elapsed = grouped(file, ' (retry)')
            if code == TIMED_OUT:
                print(
                    f'::error file={file}::ltex-cli-plus timed out on {file} again after {elapsed}s (bound {LIMIT}s)',
                    flush=True,
                )
            elif code == 0:
                print(f'::notice file={file}::ltex-cli-plus passed {file} on retry after {elapsed}s', flush=True)
        if code != 0:
            status = code
    return status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='prose',
        description='Check the markdown a change touched with ltex-cli-plus, one file at a time.',
    )
    _ = parser.add_argument(
        'base',
        nargs='?',
        default='',
        help='the commit the change is diffed against; empty, or naming no commit, checks every markdown file',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    base: str = args.base
    checkout = Path.cwd()
    with tempfile.TemporaryDirectory(prefix='prose-') as scratch:
        configuration = Path(scratch) / 'ltex.json'
        _ = configuration.write_text(json.dumps(ltex_config.configuration(checkout)))
        return check_each(chosen(git_in(checkout), base), checker_under(configuration))


if __name__ == '__main__':
    sys.exit(main())
