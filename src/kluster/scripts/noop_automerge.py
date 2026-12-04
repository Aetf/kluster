"""`noop-automerge`: whether a pull request is a candidate to merge with nobody reading it (framework/ci.md §3).

    python3 -I -S src/kluster/scripts/noop_automerge.py

`noop-automerge.yml`'s `classify` step, run from the root of a checkout. It
writes `noop=true` to the file `GITHUB_OUTPUT` names when the pull request is a
candidate, and `noop=false` beside a line saying why when it is not. A run that
fails writes no `noop` at all, which reads as not a candidate too.

A pull request is a candidate when every path it changes, both paths of a
rename, matches a pattern of `ALLOWED`; or of `ALLOWED` and `WITH_THE_BUMP`
together when it is renovate's bump of the recipe's block: its author is
`conventions.forge.RENOVATE`, it changes `RECIPE`, and that document with
`BLOCK` removed is equal, parsed, at base and head. A pattern is matched against
the whole path, and its `*` crosses `/`. Why the list holds those paths and no
others is the workflow's header.

The verdict is only as good as the list of paths it was taken on, so the list
is the whole one or the answer is a refusal: every page of the pull request's
changed files is read and counted against the number the pull request itself
reports, after the head that pull request reports is held to the one the event
named. A read that failed, an empty list and a short one each refuse; so does
a fork's pull request and one labeled `conventions.forge.EXPECT_CHANGES`,
before anything is read.

What the event says arrives in the environment, in `Event`'s variables. Both
revisions of the recipe are read through the API rather than from the checkout,
which holds the event's merge commit. Everything the run does outside this
process -- `gh api`, and `yq`, which parses a revision of the recipe into JSON
-- goes through one `Runner`, which a caller can stand in for. The job carries
no environment of this project's, so this is run by path under the runner's
`python3 -I -S`; run that way it puts the checkout's `src/` on `sys.path`
itself and needs nothing past the standard library and `kluster.conventions`.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, NamedTuple, cast

if not __package__:
    # Run by path, as the job runs it: the checkout's `src/` is not on the path
    # of an interpreter with no environment of this project's.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kluster import conventions

#: The allow-list: the patterns every changed path of a candidate matches.
ALLOWED = ('uv.lock',)

#: What joins the list in renovate's bump of the recipe's block, and in no
#: other pull request: the recipe itself, and the SDKs it regenerates.
WITH_THE_BUMP = ('Pulumi.yaml', 'sdks/**')

#: The document the SDKs under `sdks/` are generated from, and its key that
#: holds the recipe for each of them.
RECIPE = 'Pulumi.yaml'
BLOCK = 'packages'

#: How many changed files each page of the list carries; it decides only how
#: many requests the read is, never how much of the list it covers.
PER_PAGE = 100


class Ran(NamedTuple):
    """A finished command: its exit code and what it printed on each stream."""

    returncode: int
    stdout: str
    stderr: str


#: Runs a command with the text on its standard input and returns what it did;
#: it never raises for an exit code.
Runner = Callable[[Sequence[str], str], Ran]


def run(command: Sequence[str], stdin: str) -> Ran:
    """`command`, `stdin` on its standard input and its output captured as text."""
    done = subprocess.run(command, input=stdin, capture_output=True, text=True, check=False)
    return Ran(done.returncode, done.stdout, done.stderr)


class NotACandidate(Exception):
    """The pull request waits for a human; the message says why."""


@dataclass(frozen=True)
class Event:
    """What the event says about the pull request, read from the step's environment."""

    repository: str
    number: str
    author: str
    base: str
    head: str
    fork: bool
    labeled: bool

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> Event:
        """The event from `GH_REPO`, `PR`, `AUTHOR`, `BASE_SHA`, `HEAD_SHA`, `FORK` and `OVERRIDE`.

        A variable that is missing raises `KeyError`. `FORK` and `OVERRIDE`
        are true unless they are `false`, so a value nothing expected refuses.
        """
        return cls(
            repository=environ['GH_REPO'],
            number=environ['PR'],
            author=environ['AUTHOR'],
            base=environ['BASE_SHA'],
            head=environ['HEAD_SHA'],
            fork=environ['FORK'] != 'false',
            labeled=environ['OVERRIDE'] != 'false',
        )


class Change(NamedTuple):
    """One changed file as the API lists it: a rename is one change with two paths."""

    path: str
    previous: str | None

    def paths(self) -> tuple[str, ...]:
        return (self.path,) if self.previous is None else (self.path, self.previous)


def _read(runner: Runner, command: Sequence[str], stdin: str = '') -> str:
    """What `command` printed; `NotACandidate` when it failed, since a failed read decides nothing."""
    done = runner(command, stdin)
    if done.returncode != 0:
        raise NotACandidate(f'`{shlex.join(command)}` exited {done.returncode}: {done.stderr.strip()}')
    return done.stdout


def _api(runner: Runner, *arguments: str) -> Any:
    """`gh api <arguments>`, its JSON parsed."""
    return json.loads(_read(runner, ['gh', 'api', *arguments]))


def _recipe(runner: Runner, event: Event, revision: str) -> Any:
    """The recipe at `revision`, parsed."""
    endpoint = f'repos/{event.repository}/contents/{RECIPE}?ref={revision}'
    text = _read(runner, ['gh', 'api', endpoint, '--header', 'Accept: application/vnd.github.raw'])
    return json.loads(_read(runner, ['yq', '--output-format=json', '--indent=0', '.'], text))


def _without_the_block(recipe: dict[str, object]) -> str:
    """The recipe with `BLOCK` removed, as JSON text with every mapping's keys sorted."""
    return json.dumps({key: value for key, value in recipe.items() if key != BLOCK}, sort_keys=True)


def unchanged_but_for_the_block(base: object, head: object) -> bool:
    """Whether two parsed revisions of the recipe are equal once `BLOCK` is removed from each.

    Equality of parsed documents, so a comment or the order of a mapping's keys
    counts for nothing, and an edit to any key but `BLOCK` counts. That includes
    an edit to a scalar's type alone, `true` to `1` or `1` to `1.0`, which
    Python's `==` would call equal: the two are compared as canonical JSON
    text, where each type writes differently. A revision that is not a mapping
    is no recipe, and is never equal.
    """
    if not isinstance(base, dict) or not isinstance(head, dict):
        return False
    return _without_the_block(cast('dict[str, object]', base)) == _without_the_block(cast('dict[str, object]', head))


def _is_the_bump(runner: Runner, event: Event, changes: list[Change]) -> bool:
    """Whether the pull request is renovate's bump of the recipe's block, reading the recipe only when it may be."""
    if event.author != conventions.forge.RENOVATE.login:
        return False
    if all(change.path != RECIPE for change in changes):
        return False
    return unchanged_but_for_the_block(_recipe(runner, event, event.base), _recipe(runner, event, event.head))


def candidacy(event: Event, runner: Runner) -> None:
    """Return when the pull request is a candidate; raise `NotACandidate` when it is not."""
    if event.fork:
        raise NotACandidate("The pull request is a fork's")
    if event.labeled:
        raise NotACandidate(f'The pull request is labeled `{conventions.forge.EXPECT_CHANGES.name}`')
    pull = f'repos/{event.repository}/pulls/{event.number}'
    # Every page, as one list of pages, however many requests that takes.
    pages = cast(
        'list[list[dict[str, str]]]', _api(runner, '--paginate', '--slurp', f'{pull}/files?per_page={PER_PAGE}')
    )
    changes = [Change(entry['filename'], entry.get('previous_filename')) for page in pages for entry in page]
    # Read after the list, so a head that still matches is the head the list
    # describes.
    reported = cast('dict[str, Any]', _api(runner, pull))
    head = cast('str', reported['head']['sha'])
    if head != event.head:
        raise NotACandidate(f"The pull request's head is {head}, not {event.head}, which this run is for")
    count = reported['changed_files']
    if not changes or len(changes) != count:
        raise NotACandidate(f'Read {len(changes)} of the {count} changed paths')
    allowed = ALLOWED + WITH_THE_BUMP if _is_the_bump(runner, event, changes) else ALLOWED
    for change in changes:
        for path in change.paths():
            if any(fnmatchcase(path, pattern) for pattern in allowed):
                continue
            if any(fnmatchcase(path, pattern) for pattern in WITH_THE_BUMP):
                raise NotACandidate(
                    f"{path} is on the allow-list only in renovate's packages-only bump of {RECIPE}, "
                    'which this pull request is not'
                )
            raise NotACandidate(f'{path} is not on the allow-list')


def main(environ: Mapping[str, str] = os.environ, runner: Runner = run) -> int:
    event = Event.from_environ(environ)
    try:
        candidacy(event, runner)
    except NotACandidate as refused:
        print(f'{refused}; not a candidate.', flush=True)
        noop = 'false'
    else:
        print('Every changed path is on the allow-list; a candidate for the zero-diff proof.', flush=True)
        noop = 'true'
    with Path(environ['GITHUB_OUTPUT']).open('a') as sink:
        _ = sink.write(f'noop={noop}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
