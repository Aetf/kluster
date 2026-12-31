"""`prose`: the prose gate, `ltex-cli-plus` over the markdown a change touched.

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

One run of the checker reads all of them, under the client configuration
`ltex-config` writes (`kluster.scripts.ltex_config`), and its exit is this
script's: 0 where it found nothing, 3 where it reported a finding, and 1 where
it failed. Its output is printed as it comes, each finding followed by an
annotation of its file and line, which reaches the page of a workflow run. The
checker is asked to name each file as it comes to it, so the last line of a
run that hangs names the file it hangs on.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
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

#: A finding as the checker prints it: `<file>:<line>:<column>: <severity>: <message> [<RULE>]`.
FINDING = re.compile(r'(?P<file>.+?):(?P<line>\d+):(?P<column>\d+): \w+: (?P<message>.* \[[^\]]+\])\n?')

#: Runs git with the given arguments in the checkout and returns its output;
#: a non-zero exit raises `CalledProcessError`.
Git = Callable[[Sequence[str]], str]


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


def annotation(line: str) -> str | None:
    """The workflow command that annotates the finding `line` reports, or `None` where it reports none."""
    found = FINDING.fullmatch(line)
    if found is None:
        return None
    # A workflow command decodes `%` and two digits in its message, so the character itself is written so.
    message = found['message'].replace('%', '%25')
    return f'::error file={found["file"]},line={found["line"]},col={found["column"]}::{message}'


def check(files: Sequence[str], configuration: Path) -> int:
    """Run the pinned checker over `files` under `configuration`, print what it prints, and return its exit."""
    command = [
        *('mise', 'x', '--', 'ltex-cli-plus'),
        # Names each file as the checker comes to it.
        '--verbose',
        f'--client-configuration={configuration}',
        *files,
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as checker:
        assert checker.stdout is not None
        for line in checker.stdout:
            print(line, end='', flush=True)
            if (annotated := annotation(line)) is not None:
                print(annotated, flush=True)
    return checker.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='prose',
        description='Check the markdown a change touched with ltex-cli-plus.',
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
    files = chosen(git_in(checkout), base)
    if not files:
        print('no markdown changed')
        return 0
    with tempfile.TemporaryDirectory(prefix='prose-') as scratch:
        configuration = Path(scratch) / 'ltex.json'
        _ = configuration.write_text(json.dumps(ltex_config.configuration(checkout)))
        return check(files, configuration)


if __name__ == '__main__':
    sys.exit(main())
