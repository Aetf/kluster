"""`dispatch gates`, its deterministic half: a pull request's content held to its dispatch (dispatch.md §3).

Each check returns findings, sentences naming the path, line or text each is
about, so a run reports every one at once:

-   **Description** (`prbody.lint`): the description carries the ledger line
    that agrees with the dispatch's `closes` flag and every section the form
    requires (§1.1).
-   **Owned paths** (`owned`): every path the change touches is one the
    dispatch owns, or a new file the description names (§1.1 items 2 and
    5). A file owned only in a section of it is held hunk by hunk to that
    section's lines at the base, as `paths.sections` places them.
-   **Host names** (`hosts`): every host name and address the description
    names outside the sweep's patterns occurs in the tree at the head, in a
    file's text or in a path, or in a path at the base, which a change that
    deletes a file names (§1.1 item 6). A host name here is a dotted name
    whose last label is letters and which holds no capital letter. One that
    does reads like an attribute of a class or a file, a name of one label
    like any other word, and one inside a sweep's pattern like any other
    expression, and reading for these stays the reviewer's.
-   **Test names** (`tests`): every `test_…` name the description
    gives whole in a code span, outside the sweep's patterns, is a function
    or a module of Python at the head, or at the base, which a change that
    removes a test names (§1.1 item 6).
-   **The sweep** (`sweep`): each pattern the description's `## Sweep`
    names is run again over the tree at the head, as §1.1 gives its form.
    A pattern that finds nothing there is evidence only beside a control
    it fires on, and every control the section gives must fire
    (style/README.md, "Comments and docs").

The pull request is read from the forge, its dispatch from the ledger, and
its commits from the local store through `git` plumbing that reads commits
and never touches a working copy. The store holds them once the dispatcher
has fetched, and a run refuses rather than fetching for itself.
"""

from __future__ import annotations

import enum
import ipaddress
import logging
import re
import subprocess as sp
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import ledger, prbody, record
from .brief import FrontMatter, Role
from .forge import ForgeError, Gh, Issue, Issues, Merge, PullForge, PullRequest
from .paths import OwnedPath, section_lines

log = logging.getLogger(__name__)

#: How long one `git` call may take. Each reads the local store.
GIT_TIMEOUT = 120

#: The tree the sweep leaves out: generated code, whose text is its
#: generator's (AGENTS.md, "Writing the prose").
GENERATED = 'sdks/'


class PullUnreadable(ValueError):
    """The pull request belongs to no live dispatch, or its commits are not in the local store."""


class NotOpened(PullUnreadable):
    """No dispatch opened the pull request, as the records that were read have it."""


#: An alias of `Gh` that keeps an existing import resolving; new code names `Gh`, and the alias goes once nothing
#: imports it.
PullGh = Gh


# -- the dispatch a pull request belongs to -----------------------------------


@dataclass(frozen=True)
class Dispatched:
    """The dispatch that opened a pull request, as its records name it, beside the issue's other dispatches."""

    issue: Issue
    #: The dispatch that opened it, a builder's or a design's, as `dispatched`
    #: orders the ones that say so: live, or, where `ended`, one an `end` ended.
    opener: record.Dispatch
    #: The front matter it opened it under (`opening`).
    front: FrontMatter
    #: Every dispatch live on the issue, `opener` among them unless it has ended.
    live: tuple[record.Dispatch, ...]
    #: What merging the pull request ends, `opener` first: every dispatch on
    #: its branch, which merges once, and each whose `pr` it is, its reviews;
    #: the live ones, and, where `ended`, the ones ended too.
    ending: tuple[record.Dispatch, ...]
    #: The dispatcher sessions of the live dispatches on the issue whose records
    #: say they opened the pull request, or, where none is live, of the ended
    #: ones that say so.
    holders: frozenset[str]
    #: Whether a review of the pull request was dispatched on the issue, by any session, and whether or not it has
    #: ended: it is of a head, and what it read is the comment's to say.
    reviewed: bool
    #: Whether an `end` record has ended the opener.
    ended: bool = False

    @property
    def others(self) -> tuple[record.Dispatch, ...]:
        """The dispatches live on the issue that merging the pull request leaves standing."""
        ending = {d.name for d in self.ending}
        return tuple(d for d in self.live if d.name not in ending)


def opening(dispatch: record.Dispatch) -> FrontMatter | None:
    """The front matter `dispatch` opens a pull request under; None for one that holds only reviews.

    It is that of its latest record as a builder or a design, which amends those before it.
    """
    fronts = [r.front for r in dispatch.records if r.front is not None and r.front.role is not Role.REVIEW]
    return fronts[-1] if fronts else None


def openers(found: Sequence[record.Dispatch], pull: PullRequest | Merge) -> list[tuple[record.Dispatch, FrontMatter]]:
    """The dispatches of `found` whose records say they opened `pull`, each with its front matter.

    A builder or a design says so where its record names the branch, and a
    design also where its `pr` is `pull`, so a design that names neither
    opened nothing.
    """
    opened = [(d, front) for d in found if (front := opening(d)) is not None]
    return [
        (d, front)
        for d, front in opened
        if d.name.branch == pull.branch or (front.role is Role.DESIGN and front.pr == pull.number)
    ]


def _ending(
    found: Sequence[record.Dispatch], pull: PullRequest, opener: record.Dispatch
) -> tuple[record.Dispatch, ...]:
    """`opener`, then each other dispatch of `found` on `pull`'s branch or whose `pr` is `pull`, once by name."""
    of_pull = {
        d.name: d
        for d in found
        if d.name != opener.name and (d.name.branch == pull.branch or d.front.pr == pull.number)
    }
    return (opener, *of_pull.values())


def dispatched(forge: Issues, pull: PullRequest, *, ended: bool = False, on: int | None = None) -> Dispatched:
    """The live dispatch that opened `pull`; with `ended`, one an `end` ended is read beside the live.

    One order holds within an issue and across them: with `ended`, a dispatch
    on an issue the description names before one on any other, since the
    merge held the description to name its own; then a dispatch that names
    the branch before a design that names the number alone, then a live one
    before an ended one, then, among the ended, a builder before a design.
    That order can read another dispatch than the merge did, such as one
    abandoned on the branch, so its front matter does not say what the merge
    did. Raises `NotOpened` where none opened it, `PullUnreadable` where
    nothing says which of several did, and `record.RecordUnreadable` where none
    reads as having opened it and some record does not read, which may be of
    the one that did.

    The issues read are every open one carrying the claim label and every one
    the description names, which finds a claimed issue its own pull
    request's keyword has already closed, and one whose labels a close-out
    already took off. Renovate's description is a stranger's text (dispatch.md
    §1), so for one of Renovate's the issues that carry the label are read,
    the closed ones too, and none for being named. With `on`, the issue an
    earlier reading found the dispatch on, that issue alone is read. Each
    dispatch on an issue is read on its own, so one that ended leaves the
    issue's others live.
    """
    log.info("reading the ledger for the dispatch of #%d's branch %s", pull.number, pull.branch)
    named = frozenset[int]() if pull.by_renovate else ledger.references(pull.body)
    listed: dict[int, Issue] = {}
    if on is not None:
        numbers = [on]
    else:
        listed = {issue.number: issue for issue in forge.issues(label=ledger.CLAIMED, closed=pull.by_renovate)}
        numbers = sorted(listed.keys() | named)
    found: list[Dispatched] = []
    unread: list[str] = []
    for number in numbers:
        issue = listed.get(number) or forge.issue(number)
        claimed = ledger.claimed(issue)
        if not claimed and not ended:
            continue
        try:
            history = record.read(number, forge.comments(number))
        except record.RecordUnreadable as exc:
            unread.append(str(exc))
            continue
        standing = history.live if claimed else ()
        every = [*history.ended, *standing] if ended else standing
        holders = frozenset(o.live.session for o, _ in openers(standing, pull)) or frozenset(
            o.live.session for o, _ in openers(every, pull)
        )
        reviewed = any(
            r.front is not None and r.front.role is Role.REVIEW and r.front.pr == pull.number
            for d in (*history.ended, *history.live)
            for r in d.records
        )
        found += [
            Dispatched(
                issue=issue,
                opener=opener,
                front=front,
                live=standing,
                ending=_ending(standing, pull, opener),
                holders=holders,
                reviewed=reviewed,
            )
            for opener, front in openers(standing, pull)
        ]
        if ended:
            found += [
                Dispatched(
                    issue=issue,
                    opener=opener,
                    front=front,
                    live=standing,
                    ending=_ending(every, pull, opener),
                    holders=holders,
                    reviewed=reviewed,
                    ended=True,
                )
                for opener, front in openers(history.ended, pull)
            ]

    def rank(one: Dispatched) -> tuple[bool, bool, bool, bool]:
        # The branch goes before `pr`, whatever is live: a design that names a
        # builder's pull request, on its issue or another, takes nothing from
        # that builder. Two live dispatches on the branch rank alike, and two
        # ended ones by role, since no command can end one of those any more.
        by_number = one.opener.name.branch != pull.branch
        elsewhere = ended and one.issue.number not in named
        return elsewhere, by_number, one.ended, one.ended and one.front.role is Role.DESIGN

    first = min(map(rank, found), default=None)
    candidates = [one for one in found if rank(one) == first]
    if all(one.ended or one.front.role is Role.BUILDER for one in candidates):
        # Builders of one issue on the branch are one piece of work dispatched
        # again, and so are its ended dispatches: the latest speaks for them.
        candidates = list({one.issue.number: one for one in candidates}.values())
    if len(candidates) > 1:
        names = '; '.join(f'{one.opener.name} of #{one.issue.number}' for one in candidates)
        raise PullUnreadable(
            f"nothing says which dispatch opened #{pull.number}, on branch {pull.branch}: these dispatches' records "
            f'all name it: {names}. End each live one that did not open it with '
            '`dispatch abandon <issue> --dispatch <workspace>`'
        )
    if not candidates:
        which = 'dispatch, live or ended,' if ended else 'live dispatch'
        none = (
            f'#{pull.number} is on branch {pull.branch}, and no {which} of a builder or a design names that branch, '
            f'nor does a design name #{pull.number} as its `pr`'
        )
        if unread:
            raise record.RecordUnreadable(f'{none}, and these records do not read: {"; ".join(unread)}')
        raise NotOpened(none)
    return candidates[0]


# -- the local store ----------------------------------------------------------


@dataclass(frozen=True)
class Status:
    """A path a change touches, and how: `A`dded, `M`odified, `D`eleted, or its `T`ype changed."""

    kind: str
    path: str


@dataclass(frozen=True)
class Commit:
    """A commit a change holds: its full SHA and its message, subject first, as git stores it."""

    sha: str
    message: str


@dataclass(frozen=True)
class Hunk:
    """One hunk of a file's diff, by its lines at the base and at the head.

    Where `base_count` is 0 the hunk only inserts, after base line `base_start`.
    """

    base_start: int
    base_count: int
    head_start: int
    head_count: int

    def within(self, first: int, last: int) -> bool:
        """Whether every base line the hunk changes, or the place it inserts at, lies in lines `first`–`last`."""
        if self.base_count == 0:
            return first <= self.base_start <= last
        return first <= self.base_start and self.base_start + self.base_count - 1 <= last

    def __str__(self) -> str:
        if self.head_count == 0:
            return f'(a removal at the base, lines {self.base_start}–{self.base_start + self.base_count - 1})'
        return f'{self.head_start}–{self.head_start + self.head_count - 1}'


#: A hunk's header in a diff with no context: the base's start and count, then the head's.
_HUNK = re.compile(r'^@@ -(?P<bs>\d+)(?:,(?P<bc>\d+))? \+(?P<hs>\d+)(?:,(?P<hc>\d+))? @@', re.M)


@dataclass(frozen=True)
class Git:
    """The commits of the local store, through the `git` on `PATH`, run in the checkout at `root`."""

    root: Path

    def _run(self, *args: str, stdin: bytes | None = None, ok: Sequence[int] = (0,)) -> sp.CompletedProcess[bytes]:
        try:
            done = sp.run(
                ['git', '--no-pager', *args], cwd=self.root, input=stdin, capture_output=True, timeout=GIT_TIMEOUT
            )
        except (OSError, sp.TimeoutExpired) as exc:
            raise ForgeError(f'`git {" ".join(args[:3])} …` did not run: {exc}') from exc
        if done.returncode not in ok:
            detail = done.stderr.decode(errors='replace').strip() or str(done.returncode)
            raise ForgeError(f'`git {" ".join(args[:3])} …` failed: {detail}')
        return done

    def has(self, commit: str) -> bool:
        return self._run('cat-file', '-e', f'{commit}^{{commit}}', ok=(0, 1, 128)).returncode == 0

    def merge_base(self, one: str, other: str) -> str:
        return self._run('merge-base', one, other).stdout.decode().strip()

    def statuses(self, base: str, head: str) -> list[Status]:
        out = self._run('diff', '--name-status', '-z', '--no-renames', base, head).stdout.decode()
        tokens = out.split('\0')
        return [Status(kind=kind[:1], path=path) for kind, path in zip(tokens[0::2], tokens[1::2], strict=False)]

    def hunks(self, base: str, head: str, path: str) -> list[Hunk]:
        out = self._run('diff', '-U0', '--no-color', '--no-ext-diff', '--no-renames', base, head, '--', path)
        return [
            Hunk(
                base_start=int(m['bs']),
                base_count=int(m['bc'] if m['bc'] is not None else 1),
                head_start=int(m['hs']),
                head_count=int(m['hc'] if m['hc'] is not None else 1),
            )
            for m in _HUNK.finditer(out.stdout.decode(errors='replace'))
        ]

    def commits(self, base: str, head: str) -> list[Commit]:
        """The commits `head` holds that `base` does not, oldest first."""
        out = self._run('log', '--reverse', '-z', '--format=%H%n%B', f'{base}..{head}').stdout.decode(errors='replace')
        found: list[Commit] = []
        for entry in out.split('\0'):
            sha, _, message = entry.lstrip('\n').partition('\n')
            if sha:
                found.append(Commit(sha, message.rstrip('\n')))
        return found

    def text(self, commit: str, path: str) -> str | None:
        """The text of `path` at `commit`; None where it is not there."""
        done = self._run('cat-file', 'blob', f'{commit}:{path}', ok=(0, 128))
        return done.stdout.decode(errors='replace') if done.returncode == 0 else None

    def paths(self, commit: str) -> list[str]:
        return [p for p in self._run('ls-tree', '-r', '-z', '--name-only', commit).stdout.decode().split('\0') if p]

    def contains(self, commit: str, needle: str) -> bool:
        """Whether a tracked file's text at `commit` holds `needle`, in any case."""
        return self._run('grep', '-q', '-F', '-i', '-I', '-e', needle, commit, '--', ok=(0, 1)).returncode == 0

    def texts(self, commit: str) -> Iterator[tuple[str, str]]:
        """Each tracked file at `commit` that is UTF-8 text, with its text."""
        listed = self._run('ls-tree', '-r', '-z', commit).stdout.decode().split('\0')
        blobs = [
            (meta.split()[2], path)
            for meta, _, path in (entry.partition('\t') for entry in listed if entry)
            if meta.split()[1] == 'blob'
        ]
        out = self._run('cat-file', '--batch', stdin=''.join(f'{oid}\n' for oid, _ in blobs).encode()).stdout
        offset = 0
        for _, path in blobs:
            header_end = out.index(b'\n', offset)
            size = int(out[offset:header_end].split()[2])
            content = out[header_end + 1 : header_end + 1 + size]
            offset = header_end + 1 + size + 1
            try:
                yield path, content.decode()
            except UnicodeDecodeError:
                continue


# -- owned paths --------------------------------------------------------------


def owned(
    statuses: Sequence[Status],
    owned_paths: Sequence[OwnedPath],
    body: str,
    hunks: Callable[[str], Sequence[Hunk]],
    base_text: Callable[[str], str | None],
) -> tuple[list[str], list[str]]:
    """The findings on paths the change touches outside what the dispatch owns; and notes on disclosed new files."""
    findings: list[str] = []
    notes: list[str] = []
    for status in statuses:
        path = status.path
        if any(o.section is None and o.owns(path) for o in owned_paths):
            continue
        sections = [o.section for o in owned_paths if o.section is not None and o.path == path]
        if not sections:
            if status.kind == 'A' and path in body:
                notes.append(f'{path} is a new file outside the owned paths, which the description names')
            elif status.kind == 'A':
                findings.append(
                    f'{path} is a new file outside the owned paths, and the description does not name it '
                    '(dispatch.md §1.1 item 5)'
                )
            else:
                findings.append(f'{path} is outside the owned paths')
            continue
        named = ', '.join(sections)
        text = base_text(path)
        if status.kind != 'M' or text is None:
            findings.append(f'{path} is owned only in {named}, and the change does not edit it in place')
            continue
        ranges: list[tuple[int, int]] = []
        for section in sections:
            found = section_lines(text, section)
            if isinstance(found, str):
                findings.append(f'{path}#{section}: {found}')
            else:
                ranges.append(found)
        owned_lines = ', '.join(f'{first}–{last}' for first, last in ranges) or 'nothing'
        findings += [
            f'{path}:{hunk} lies outside {named}, lines {owned_lines} at the base'
            for hunk in hunks(path)
            if not any(hunk.within(first, last) for first, last in ranges)
        ]
    return findings, notes


# -- host names ---------------------------------------------------------------

#: A dotted name in lower case: labels of letters, digits and hyphens, the last of letters alone. The labels ahead of
#: a capital letter, as in `module.Class.attribute`, are no name of their own.
_DOTTED = re.compile(r'(?<![\w.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}(?![\w-]|\.[\w.-]*[A-Z])')
#: Something shaped like an IPv4 address, which `ipaddress` then confirms.
_IPV4 = re.compile(r'(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w]|\.\d)')
#: Something shaped like an IPv6 address, which `ipaddress` then confirms.
_IPV6 = re.compile(r'(?<![\w:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![\w:])')


def _address(candidate: str) -> bool:
    try:
        _ = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    return True


def _named(text: str) -> Counter[str]:
    """How often `text` names each host name and address, in the order it first names them."""
    found = [m[0] for m in _DOTTED.finditer(text)]
    found += [m[0] for pattern in (_IPV4, _IPV6) for m in pattern.finditer(text) if _address(m[0])]
    return Counter(found)


def host_names(body: str) -> list[str]:
    """The host names and addresses `body` names outside the sweep's `patterns`, each once, as it first names them.

    What a pattern holds is taken off by count: no name spans the backticks
    around a pattern, so one the body names more often than its patterns do
    is named outside them too, in a pattern's control or in prose.
    """
    named = _named(body)
    for pattern in patterns(body):
        named -= _named(pattern.text)
    return list(named)


def hosts(body: str, paths: Sequence[str], contains: Callable[[str], bool]) -> list[str]:
    """The findings on the `host_names` of `body` that the tree holds nowhere.

    `paths` are the tree's paths at the head and at the base; `contains`
    answers whether a file's text at the head holds a string, in any case.
    """
    lowered = [path.lower() for path in paths]
    return [
        f'{name} is named in the description and occurs nowhere in the tree at the head (dispatch.md §1.1 item 6)'
        for name in host_names(body)
        if not any(name.lower() in path for path in lowered) and not contains(name)
    ]


# -- test names ---------------------------------------------------------------

#: A fenced block, to its closing line or the end of the text.
_FENCED = re.compile(r'^[ \t]*(?P<fence>`{3,}|~{3,})[^`\n]*$.*?(?:^[ \t]*(?P=fence)|\Z)', re.M | re.S)
#: A code span, which ends within its paragraph: a run of backticks, its content, the same run.
_SPAN = re.compile(r'(?<!`)(?P<ticks>`+)(?!`)(?P<span>(?:(?!\n[ \t]*\n).)+?)(?<!`)(?P=ticks)(?!`)', re.S)
#: A test's whole name. What a wildcard, a brace, a placeholder or an ellipsis touches is part of a pattern; an
#: opening bracket ends a name, since a case's id follows it there.
_TEST_NAME = re.compile(r'(?<![\w*?])test_\w*[^\W_](?![\w*?{<…]|\.\.)')
#: The definition of a test, in the text of a Python file.
_TEST_DEFINITION = re.compile(r'^[ \t]*(?:async[ \t]+)?def[ \t]+(test_\w+)', re.M)


def test_names(texts: Iterable[tuple[str, str]]) -> set[str]:
    """The name of every test function and test module among `texts`, a tree's files by path."""
    found: set[str] = set()
    for path, text in texts:
        file = PurePosixPath(path)
        if file.suffix != '.py':
            continue
        if file.stem.startswith('test_'):
            found.add(file.stem)
        found.update(_TEST_DEFINITION.findall(text))
    return found


def tests(body: str, held: Set[str]) -> list[str]:
    """The findings on the tests `body` names in a code span that are not among `held`, each once.

    What a sweep's pattern holds is taken off by count, as `host_names` does.
    """
    spans = [m['span'] for m in _SPAN.finditer(_FENCED.sub('', body))]
    named = Counter(name for span in spans for name in _TEST_NAME.findall(span))
    for pattern in patterns(body):
        named -= Counter(_TEST_NAME.findall(pattern.text))
    return [
        f'{name} is named in the description as a test, and is no function or module of the tree, at the head or at '
        'the base (dispatch.md §1.1 item 6)'
        for name in named
        if name not in held
    ]


# -- the sweep ----------------------------------------------------------------

#: A list item at the top level of a section: its marker, then its text.
_ITEM = re.compile(r'^ {0,1}[-*+][ \t]+')
#: A code span opening an item's text: its run of backticks, its content, the same run.
_OPENING_SPAN = re.compile(r'\A(?P<ticks>`+)(?P<span>.+?)(?P=ticks)(?!`)')
#: The control an item names: `Control:`, then the string in straight or curly quotes.
_ITEM_CONTROL = re.compile(r'\bcontrol:\s*(?:"(?P<straight>[^"]*)"|“(?P<curly>[^”]*)”)', re.I)


@dataclass(frozen=True)
class Pattern:
    """A pattern the sweep names, and the control it names for it."""

    text: str
    control: str | None


def _items(section: str) -> Iterator[str]:
    """Each top-level list item of `section`, its lines joined and its whitespace collapsed."""
    item: list[str] | None = None
    for line in section.split('\n'):
        if _ITEM.match(line):
            if item is not None:
                yield ' '.join(' '.join(item).split())
            item = [_ITEM.sub('', line, count=1)]
        elif item is not None and (line.startswith((' ', '\t')) or not line.strip()):
            item.append(line)
        elif item is not None:
            yield ' '.join(' '.join(item).split())
            item = None
    if item is not None:
        yield ' '.join(' '.join(item).split())


def patterns(body: str) -> list[Pattern]:
    """Each pattern the `## Sweep` section names: a top-level list item that opens with it in a code span."""
    section = prbody.sections(body).get(prbody.Section.SWEEP.value, '')
    found: list[Pattern] = []
    for item in _items(section):
        span = _OPENING_SPAN.match(item)
        if span is None:
            continue
        text = span['span']
        if text.startswith(' ') and text.endswith(' ') and text.strip():
            text = text[1:-1]
        control = _ITEM_CONTROL.search(item[span.end() :])
        found.append(Pattern(text, control['straight'] or control['curly'] if control else None))
    return found


@dataclass(frozen=True)
class Swept:
    """One pattern run again over the tree."""

    pattern: Pattern
    #: How many files it matched in; None where it does not compile.
    files: int | None
    #: Whether its control fires it; None where it names none.
    fires: bool | None


def sweep(body: str, texts: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """The findings and the notes of the sweep run again over `texts`, by path.

    Every pass is over text whose whitespace is collapsed, under `re.S | re.I`.
    """
    named = patterns(body)
    if not named:
        return [
            f'`## {prbody.Section.SWEEP}` names no pattern as a list item that opens with it in a code span '
            '(dispatch.md §1.1)'
        ], []
    folded = {path: ' '.join(text.split()) for path, text in texts.items()}
    findings: list[str] = []
    runs: list[Swept] = []
    for pattern in named:
        try:
            compiled = re.compile(pattern.text, re.S | re.I)
        except re.error as exc:
            findings.append(f'`{pattern.text}` does not compile: {exc}')
            runs.append(Swept(pattern, None, None))
            continue
        files = sum(1 for text in folded.values() if compiled.search(text))
        fires = None if pattern.control is None else compiled.search(' '.join(pattern.control.split())) is not None
        runs.append(Swept(pattern, files, fires))
        if fires is False:
            findings.append(f'`{pattern.text}` does not fire on its control "{pattern.control}"')
        elif files == 0 and fires is None:
            findings.append(
                f'`{pattern.text}` finds nothing at the head and names no control it fires on, so its silence '
                'is no evidence (style/README.md, "Comments and docs")'
            )
    notes = [f'the sweep ran {len(named)} patterns again over {len(folded)} files at the head']
    notes += [
        f'`{run.pattern.text}`: {run.files} file{"" if run.files == 1 else "s"}'
        + ('' if run.fires is None else ', and its control fires' if run.fires else ', and its control does not fire')
        for run in runs
        if run.files is not None
    ]
    if not folded:
        findings.append('the sweep read no files at the head, so it found nothing about the repository')
    return findings, notes


# -- the run ------------------------------------------------------------------


class Check(enum.StrEnum):
    """A check `gates` runs, by what its findings are about."""

    DESCRIPTION = 'description'
    OWNED = 'owned-paths'
    HOSTS = 'host-names'
    TESTS = 'test-names'
    SWEEP = 'sweep'


@dataclass(frozen=True)
class Report:
    """What `gates` found: each check's findings, and the notes that are no finding."""

    findings: tuple[tuple[Check, str], ...]
    notes: tuple[tuple[Check, str], ...]


def gates(forge: PullForge, git: Git, number: int) -> Report:
    """The deterministic checks of pull request `number`. Raises `PullUnreadable`."""
    log.info('reading #%d', number)
    pull = forge.pull_request(number)
    dispatch = dispatched(forge, pull)
    missing = [sha for sha in (pull.head, pull.base) if not git.has(sha)]
    if missing:
        raise PullUnreadable(
            f'the local store holds no commit {", ".join(missing)} of #{number}: fetch first, which §2 rule 4 '
            "follows with the primary's rebase"
        )
    base = git.merge_base(pull.base, pull.head)
    log.info('reading the change of #%d against %s', number, base[:12])
    description_findings = (
        [f'the record of #{dispatch.issue.number} says nothing of `closes`']
        if dispatch.front.closes is None
        else prbody.lint(pull.body, issue=dispatch.issue.number, closes=dispatch.front.closes)
    )
    owned_findings, owned_notes = owned(
        git.statuses(base, pull.head),
        dispatch.front.owned,
        pull.body,
        lambda path: git.hunks(base, pull.head, path),
        lambda path: git.text(base, path),
    )
    log.info('reading the tree at %s', pull.head[:12])
    paths = [*git.paths(pull.head), *git.paths(base)]
    host_findings = hosts(pull.body, paths, lambda name: git.contains(pull.head, name))
    texts = {path: text for path, text in git.texts(pull.head) if not path.startswith(GENERATED)}
    test_findings = tests(pull.body, test_names(texts.items()) | test_names(git.texts(base)))
    sweep_findings, sweep_notes = sweep(pull.body, texts)
    return Report(
        findings=tuple(
            [(Check.DESCRIPTION, f) for f in description_findings]
            + [(Check.OWNED, f) for f in owned_findings]
            + [(Check.HOSTS, f) for f in host_findings]
            + [(Check.TESTS, f) for f in test_findings]
            + [(Check.SWEEP, f) for f in sweep_findings]
        ),
        notes=tuple([(Check.OWNED, n) for n in owned_notes] + [(Check.SWEEP, n) for n in sweep_notes]),
    )
