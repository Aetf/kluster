"""The memory directory: markdown notes with front matter, read, searched and replaced one at a time.

The directory is shared. Syncthing carries it to other machines, whose
programs write the same notes, so nothing here is the only writer, and
nothing here holds state: the index and the search are derived from the
notes at each call. A parsed note is kept in memory only for as long as its
file's size, times and inode stay the same.

**A path names a note** where it is relative, ends in `.md`, and has no
segment that is empty or opens with a dot, which leaves out `.`, `..` and
every hidden name. It is opened one segment at a time from the directory, no
link followed at any of them, and only a regular file is read or replaced: a
link another device synced in reaches nothing.

**A write is a compare-and-swap** (`Store.write`). It writes a temporary file
beside the note and flushes it, then, under a lock, compares the SHA-256 of
the note as it stands with the hash its caller read, and renames the
temporary file over the note. A new note is linked into place instead, which
fails where the name exists. So:

-   Between callers of one `Store` it is exact: of two writers on one hash,
    one wins. Two stores over one directory, in two processes, are not held
    to that.
-   Against Syncthing it is not. Syncthing takes no lock, so a version it
    puts in place between the compare and the rename is overwritten. In the
    other order nothing is lost: Syncthing keeps one of two concurrent
    versions as a conflict copy (`CONFLICT`), which is never written here nor
    listed among the notes, and which `Store.index` names.
-   No reader sees part of a note, and a write cut short leaves only its
    temporary file, whose name Syncthing neither syncs nor keeps (`TEMPORARY`).

The flush hands the note to the filesystem, and a network filesystem's server
decides what that is worth: one exported `async` acknowledges a flush before
its disk has the note, so its crash can take back a write that was answered
here as done.

**The rules are one file and the files it imports** (`Store.rules`). An import
is a line that is `@path` and nothing else, the path relative to the file. The
file it names is read as any note is and stands in the line's place. One that
cannot be taken leaves its line as it is, and is named.

**Every call has a deadline** (`Store.deadline`). A directory on a hard network
mount blocks for as long as its server is away, so each call runs on a thread
of its own and is answered `Unavailable` once its time is up. A write whose
time is up does not rename. One already in its rename may still land when the
server is back, which its answer says.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import errno
import hashlib
import json
import os
import re
import secrets
import stat
import threading
import time
import unicodedata
from collections.abc import Callable, Generator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

__all__ = (
    'CONFLICT',
    'CUT',
    'DEADLINE',
    'INDEX_FILE',
    'MAX_BYTES',
    'MAX_CALLS',
    'MAX_DESCRIPTION',
    'MAX_FRONT_MATTER',
    'MAX_HITS',
    'MAX_NAME',
    'MAX_NOTES',
    'MAX_QUERY',
    'TEMPORARY',
    'Document',
    'Found',
    'Hit',
    'Index',
    'Left',
    'Listed',
    'Refused',
    'Rules',
    'Store',
    'Unavailable',
    'cut',
    'has_front_matter',
    'note_segments',
    'weight',
)

#: The largest note read or written, in bytes: 128 KiB. A note is loaded whole
#: into a model's context, where this much is some thirty thousand tokens, and
#: it is over three times the largest a memory directory in use holds, 36 KiB.
MAX_BYTES = 128 * 1024

#: The longest front matter read, in characters. A note's keys are a handful of
#: values of a line each. A megabyte of YAML takes some twenty seconds and
#: hundreds of megabytes of memory to parse, so its length bounds the parse.
MAX_FRONT_MATTER = 8 * 1024

#: The longest `name` and the longest `description` a write may give a note, in
#: characters. The index hands both of every note to every surface that loads
#: it: a name is a title, and a description a line or a few of what the note
#: holds. A listing cuts a longer one, of a note written elsewhere, there.
MAX_NAME = 100
MAX_DESCRIPTION = 1000

#: What ends a name or a description a listing cut.
CUT = ' […]'

#: The most notes the directory holds before no more are created here: nine
#: times what the one in use holds. A caller that creates notes in a loop
#: fills every machine the directory is shared with, and at the size bound
#: this many are 250 MiB.
MAX_NOTES = 2000

#: The longest name of a file or a directory, in bytes, on every filesystem a note is on.
MAX_SEGMENT = 255

#: The most notes a search answers with, best first; what it leaves out is counted.
MAX_HITS = 50

#: The longest search, in characters. Every word of one is looked for in every note.
MAX_QUERY = 1000

#: How many characters of a line a search shows, and how many of them stand before the word it found.
CONTEXT = 240
CONTEXT_BEFORE = 80

#: The index Claude Code keeps of the notes it writes. Every machine's own
#: session edits it, so a second kind of writer would turn each pair of notes
#: added at once into a conflict copy of it: it is read here and never written.
INDEX_FILE = 'MEMORY.md'

#: What Syncthing puts in the name of the losing one of two concurrent
#: versions (`isConflict` in `lib/model/folder_sendrecv.go`, at v2.1.2).
CONFLICT = '.sync-conflict-'

#: How the name of a temporary file opens. Syncthing's `IsTemporary`
#: (`lib/fs/tempname.go`, at v2.1.2) reads nothing else of it: it announces no
#: such file, and removes one that is a day old.
TEMPORARY = '.syncthing.'

#: The mode a new note is created with, whatever the process's umask.
MODE = 0o644

#: How long a call may take, in seconds.
DEADLINE = 10

#: How many calls run at once. A call whose server is away holds its thread
#: until the server is back, and those past this number wait in line and are
#: answered at their deadline without having touched the directory.
THREADS = 8

#: The most calls in hand, running or in line. Past it the directory has
#: stopped answering, and a call is answered at once and leaves nothing behind.
MAX_CALLS = 4 * THREADS

#: What a file's name may not hold on Windows, and the names it keeps for
#: devices, whatever follows their first dot.
_NOT_ON_WINDOWS = re.compile(r'[<>:"\\|?*]|^(?:con|prn|aux|nul|(?:com|lpt)[0-9])[ ]*(?:\.|$)', re.IGNORECASE)

#: What reading YAML raises over a document that is not one. Beside its own
#: errors PyYAML lets through whatever Python raises while it builds a value:
#: a date with a thirteenth month, a tag over a scalar it does not fit, a
#: nesting deeper than the stack.
_NOT_YAML = (yaml.YAMLError, ValueError, TypeError, LookupError, AttributeError, OverflowError, RecursionError)

#: Front matter: the lines between a `---` that opens the note and the next one.
_FRONT_MATTER = re.compile(r'\A---[ \t]*\r?\n(?P<yaml>.*?)^---[ \t]*(?:\r?\n|\Z)', re.DOTALL | re.MULTILINE)

#: An import: a line of its own.
_IMPORT = re.compile(r'^@(?P<path>\S+)[ \t]*(?=\r?$)', re.MULTILINE)

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC

#: `O_NONBLOCK`, so opening a pipe that stands where a note should does not wait for its writer.
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class Refused(Exception):
    """What the caller asked for cannot be done, in a sentence for the caller. Nothing was changed."""


class Unavailable(Exception):
    """The directory did not answer in time, or failed, in a sentence for the caller."""


class _Busy(Unavailable):
    """`MAX_CALLS` calls are in hand, and this one was turned away before it touched the directory."""


@dataclass(frozen=True)
class Document:
    """A note whole, with the hash that a write replacing it is asked for."""

    path: str
    content: str
    hash: str


@dataclass(frozen=True)
class Listed:
    """A note as the index names it, a long `name` or `description` cut (`CUT`), and `None` where its front matter gives none."""

    path: str
    name: str | None
    description: str | None


@dataclass(frozen=True)
class Index:
    """Every note, and every conflict copy, by path."""

    notes: list[Listed]
    conflicts: list[str]


@dataclass(frozen=True)
class Hit:
    """A note a search found, with the first line of its body that holds the most of the words, or none where no line holds any."""

    path: str
    name: str | None
    description: str | None
    line: str | None


@dataclass(frozen=True)
class Found:
    """What a search found, best first, and how many more notes it leaves out."""

    hits: list[Hit]
    omitted: int


@dataclass(frozen=True)
class Left:
    """An import whose line the rules leave as it is: the path as it is written there, and why."""

    path: str
    why: str


@dataclass(frozen=True)
class Rules:
    """The rules with their imports in place, the files they are made of in the order they stand, and the imports left."""

    text: str
    files: list[str]
    left: list[Left]


@dataclass(frozen=True)
class _Note:
    """A note as the index and the search read it, its `name` and `description` whole."""

    path: str
    name: str | None
    description: str | None
    body: str

    @property
    def listed(self) -> Listed:
        return Listed(self.path, cut(self.name, MAX_NAME), cut(self.description, MAX_DESCRIPTION))


def cut(text: str | None, longest: int) -> str | None:
    """`text`, or its first `longest` characters and `CUT` where it has more."""
    return text if text is None or len(text) <= longest else text[:longest] + CUT


#: What tells one state of a file from another without reading it.
type _Version = tuple[int, int, int, int]


@dataclass(frozen=True)
class _File:
    """A regular file as it was read: its bytes, its mode and its version."""

    data: bytes
    mode: int
    version: _Version

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def _version(status: os.stat_result) -> _Version:
    """The version of the file `status` is of.

    A note put in place by a rename is another inode. One written in place has
    another change time, which is only as fine as the filesystem's clock, some
    milliseconds. So one miss is left: a note read between two writes in place
    of one size within one tick, whose first text the index and the search
    answer until the file next changes. Neither writer of this directory makes
    it: Syncthing and `Store.write` both rename.
    """
    return status.st_size, status.st_mtime_ns, status.st_ctime_ns, status.st_ino


def _visible(segment: str) -> bool:
    """Whether a segment of a path may name something here: not empty, not hidden, and a name that UTF-8 and the filesystem can write."""
    return (
        bool(segment)
        and not segment.startswith('.')
        and not any(unicodedata.category(character) in ('Cc', 'Cs') for character in segment)
        and len(segment.encode()) <= MAX_SEGMENT
    )


def note_segments(path: str) -> tuple[str, ...]:
    """The segments of a note's path, or `Refused` where `path` does not name one."""
    segments = tuple(path.split('/'))
    if not all(_visible(segment) for segment in segments) or not path.endswith('.md'):
        raise Refused(
            f'{path!r} names no note: a path is relative, ends in .md, and has no segment that is empty or opens with a dot'
        )
    return segments


class _Loader(yaml.SafeLoader):
    """`SafeLoader` without anchors, and so without aliases: a few lines of those can stand for more values than memory holds."""

    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node | None:
        node = super().compose_node(parent, index)
        if self.anchors:
            raise yaml.YAMLError('it holds an anchor, which front matter here does not use')
        return node


def _check_new_name(name: str) -> None:
    """`Refused` where a machine that shares the directory could not hold a file of this name."""
    if _NOT_ON_WINDOWS.search(name):
        raise Refused(f'{name!r} is no name on every machine: one of <>:"\\|?* stands in it, or it names a device')


def _alike(name: str) -> str:
    """`name` as Windows and macOS compare it, so two names that agree here are one file there."""
    return unicodedata.normalize('NFC', unicodedata.normalize('NFC', name).casefold())


def _encoded(text: str) -> bytes:
    """The bytes a note of `text` is, or `Refused` where they are over `MAX_BYTES` or UTF-8 has none."""
    try:
        data = text.encode()
    except UnicodeEncodeError as error:
        raise Refused('the note is not text that UTF-8 can write') from error
    if len(data) > MAX_BYTES:
        raise Refused(f'the note is {len(data)} bytes, over the {MAX_BYTES} a note may have')
    return data


def weight(value: object) -> int:
    """How many characters `value` takes in an answer, written as JSON."""
    return len(json.dumps(value, ensure_ascii=False, default=dataclasses.asdict))


def _resolved(written: str, above: tuple[str, ...]) -> str:
    """The path under the root of the file an import `written` in the directory `above` names, or `Refused` where it leaves the root."""
    segments = list(above)
    for segment in written.split('/'):
        if segment == '..' and segments:
            segments.pop()
        elif segment == '..' or written.startswith('/'):
            raise Refused(f'{written} leaves the directory of the notes')
        elif segment != '.':
            segments.append(segment)
    return '/'.join(segments)


def has_front_matter(text: str) -> bool:
    """Whether `text` opens with front matter, a sound one or not."""
    return _FRONT_MATTER.match(text) is not None


def _front_matter(text: str) -> tuple[re.Match[str], yaml.MappingNode, dict[object, object]]:
    """Where `text`'s front matter stands, as YAML nodes and as values, or `Refused` where it opens with none that is a mapping."""
    found = _FRONT_MATTER.match(text)
    if found is None:
        raise Refused('the note does not open with front matter, a YAML mapping between two lines of ---')
    if len(found['yaml']) > MAX_FRONT_MATTER:
        raise Refused(f'the front matter is over {MAX_FRONT_MATTER} characters')
    try:
        node = _Loader(found['yaml']).get_single_node()
        values: object = yaml.load(found['yaml'], _Loader)
    except _NOT_YAML as error:
        raise Refused(f'the front matter is not YAML: {error}') from error
    if not isinstance(node, yaml.MappingNode) or not isinstance(values, dict):
        raise Refused('the front matter is not a YAML mapping')
    return found, node, cast('dict[object, object]', values)


def _string(values: dict[object, object], key: str) -> str | None:
    """The string `key` holds, or `None` where it holds none, or only space."""
    value = values.get(key)
    return value if isinstance(value, str) and value.strip() else None


def _signed(text: str, source: str) -> str:
    """`text` with `source` as its front matter's `source`, everything else as it was, or `Refused` where its front matter is not one a note has.

    A note has a `name` and a `description`, both strings of one line, not
    empty and no longer than `MAX_NAME` and `MAX_DESCRIPTION`. Where it has them, `status` is a string, `valid_until` a date, and
    `requires` a list of strings.

    The line is edited in place rather than the mapping written again, so the
    note keeps its own YAML: its order, its quoting and its comments.
    """
    found, node, values = _front_matter(text)
    for key, longest in (('name', MAX_NAME), ('description', MAX_DESCRIPTION)):
        value = _string(values, key)
        if value is None or len(value) > longest or len(value.strip().splitlines()) > 1:
            raise Refused(f'the front matter needs `{key}`, a string of one line and at most {longest} characters')
    if 'status' in values and _string(values, 'status') is None:
        raise Refused('`status` in the front matter is a string, or is left out')
    if 'valid_until' in values and not isinstance(values['valid_until'], dt.date):
        raise Refused('`valid_until` in the front matter is a date written YYYY-MM-DD with no quotes, or is left out')
    if 'requires' in values:
        requires = values['requires']
        if not isinstance(requires, list) or not all(isinstance(each, str) for each in cast('list[object]', requires)):
            raise Refused('`requires` in the front matter is a list of strings, or is left out')

    keys = [key.value for key, _ in node.value if isinstance(key, yaml.ScalarNode)]
    if len(set(keys)) != len(keys):
        raise Refused('the front matter gives a key twice')
    if values.get('source') == source:
        return text

    before = found['yaml']
    # JSON's string is YAML's double-quoted one.
    line = f'source: {json.dumps(source)}'
    entry = next(((key, value) for key, value in node.value if key.value == 'source'), None)
    if entry is None:
        newline = '\r\n' if before.endswith('\r\n') else '\n'
        after = f'{before}{" " * node.start_mark.column}{line}{newline}'
    else:
        key, value = entry
        start, end = key.start_mark.index, value.end_mark.index
        # A value that spans lines ends where the next key starts, its last line break included.
        after = before[:start] + line + ('\n' if before[start:end].endswith('\n') else '') + before[end:]
    signed = text[: found.start('yaml')] + after + text[found.end('yaml') :]
    try:
        kept = _front_matter(signed)[2] == {**values, 'source': source}
    except (Refused, RecursionError):
        kept = False
    if not kept:
        raise Refused(
            'the front matter is written in a way `source` cannot be set in: write one `key: value` to a line'
        )
    return signed


def _parsed(path: str, data: bytes) -> _Note:
    """A note as the index and the search read it. One whose front matter gives nothing is a note all the same."""
    text = data.decode(errors='replace')
    try:
        found, _, values = _front_matter(text)
    except Refused:
        return _Note(path, None, None, text)
    return _Note(path, _string(values, 'name'), _string(values, 'description'), text[found.end() :])


def _folded(text: str) -> str:
    """`text` as a search compares it: compatibility forms and case put aside."""
    return unicodedata.normalize('NFKC', text).casefold()


def _line(body: str, words: list[str]) -> str | None:
    """The first line of `body` that holds the most of `words`, cut to about `CONTEXT` characters around one of them."""
    held, line = max(
        ((sum(word in _folded(line) for word in words), line) for line in body.splitlines()),
        key=lambda each: each[0],
        default=(0, ''),
    )
    if not held:
        return None
    folded = _folded(line)
    start = max(0, min(folded.index(word) for word in words if word in folded) - CONTEXT_BEFORE)
    return line[start : start + CONTEXT].strip()


def _matched(note: _Note, words: list[str]) -> int:
    """How well `note` matches: 0 where a word is missing, and else, over the words, 3 for each its name holds, 2 its description, 1 its body."""
    # A note without a name is known by its path.
    places = (
        (3, _folded(note.name or note.path)),
        (2, _folded(note.description or '')),
        (1, _folded(note.body)),
    )
    best = [next((worth for worth, text in places if word in text), 0) for word in words]
    return sum(best) if all(best) else 0


@contextmanager
def _opened(name: str | Path, flags: int, directory: int | None = None) -> Generator[int]:
    descriptor = os.open(name, flags, dir_fd=directory)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _is_no_note(error: OSError) -> bool:
    """Whether opening a segment failed because a link, or another kind of file, stands there."""
    return error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENXIO)


def _file(directory: int, name: str) -> _File:
    """The regular file `name` in `directory`, or `Refused` where something else stands there or it is over `MAX_BYTES`."""
    try:
        with _opened(name, _FILE, directory) as descriptor:
            status = os.fstat(descriptor)
            if not stat.S_ISREG(status.st_mode):
                raise Refused(f'{name} is not a file')
            with os.fdopen(descriptor, 'rb', closefd=False) as stream:
                data = stream.read(MAX_BYTES + 1)
    except OSError as error:
        if _is_no_note(error):
            raise Refused(f'{name} is not a file') from error
        raise
    if len(data) > MAX_BYTES:
        raise Refused(f'{name} is over {MAX_BYTES} bytes')
    return _File(data, stat.S_IMODE(status.st_mode), _version(status))


class Store:
    """The notes under `root`, each call answered within `deadline` seconds, as `deadline` stood when the call was made."""

    def __init__(self, root: Path, *, deadline: float = DEADLINE) -> None:
        self.root = root
        self.deadline = deadline
        self._swap = threading.Lock()
        self._in_hand = threading.BoundedSemaphore(MAX_CALLS)
        self._threads = ThreadPoolExecutor(THREADS, thread_name_prefix='store')
        #: The notes as the last walk of the directory parsed them.
        self._notes: dict[str, tuple[_Version, _Note]] = {}

    def check(self) -> None:
        """Ask the directory's server whether it answers, `Unavailable` where it does not.

        `statvfs` is the question because a network filesystem's client
        answers it from no cache.
        """

        def work(_until: float) -> None:
            with _opened(self.root, _DIRECTORY) as root:
                os.statvfs(root)

        self._answered(work)

    def read(self, path: str) -> Document:
        """The note at `path`, a conflict copy included."""
        return self._answered(lambda _until: self._document(path))

    def rules(self, path: str, longest: int) -> Rules:
        """The file at `path` with the file each of its imports names in the import's place, in at most `longest` characters (`weight`).

        An import in a file that was imported is text like the rest. One in
        the file at `path` is left where it names no file that can be read
        here, one that is in the rules already, or one there is no room for. A
        file at `path` that is itself over `longest` is cut (`CUT`).
        """

        def work(until: float) -> Rules:
            text = self._document(path).content
            while weight(text) > longest:
                text = text[: len(text) * longest // weight(text) - len(CUT)] + CUT
            room = longest - weight(text)
            files = [path]
            left: list[Left] = []

            def placed(line: re.Match[str]) -> str:
                nonlocal room
                self._in_time(until)
                try:
                    name = _resolved(line['path'], note_segments(path)[:-1])
                    if name in files:
                        raise Refused(f'{name} is in the rules already')
                    body = self._document(name).content.removesuffix('\n')
                    if weight(body) > room:
                        raise Refused(f'there is no room left for {name}')
                except (Refused, PermissionError) as error:
                    why = str(error) if isinstance(error, Refused) else f'{line["path"]} cannot be opened'
                    left.append(Left(line['path'], why))
                    return line[0]
                files.append(name)
                room -= weight(body)
                return body

            return Rules(_IMPORT.sub(placed, text), files, left)

        return self._answered(work)

    def index(self) -> Index:
        """Every note, and every conflict copy, by path."""

        def work(_until: float) -> Index:
            notes, conflicts = self._walk()
            return Index([note.listed for note in notes], conflicts)

        return self._answered(work)

    def search(self, query: str) -> Found:
        """The notes that hold every word of `query`, in their name, their description or their body.

        A word is found inside a longer one too, which is what finds a word of
        a language written without spaces. The best come first: a word counts
        most in a note's name, then in its description, then in its body.
        """
        if len(query) > MAX_QUERY:
            raise Refused(f'a search is at most {MAX_QUERY} characters')
        words = _folded(query).split()
        if not words:
            raise Refused('a search needs a word')

        def work(_until: float) -> Found:
            matches = [(worth, note) for note in self._walk()[0] if (worth := _matched(note, words))]
            matches.sort(key=lambda match: (-match[0], match[1].path))
            hits = [
                Hit(note.path, note.listed.name, note.listed.description, _line(note.body, words))
                for _, note in matches[:MAX_HITS]
            ]
            return Found(hits, len(matches) - len(hits))

        return self._answered(work)

    def write(self, path: str, content: str, *, source: str, expected_hash: str | None = None) -> str:
        """Replace the note at `path` whose hash is `expected_hash`, or create it where that is `None`; answer the hash of the note as written.

        The note as written carries `source` in its front matter, whatever
        `content` says there (`_signed`), so its hash is not `content`'s. A
        note replaced keeps its mode. A file with no front matter may be
        replaced by one with none, which is written as it is and carries no
        `source`. The directory a note goes into exists already: none is made.
        A new note is refused under a name another machine could not hold
        beside those there are, and once the directory holds `MAX_NOTES`; one
        that exists is replaced whatever its name.
        """
        segments = note_segments(path)
        name = segments[-1]
        if name == INDEX_FILE:
            raise Refused(f'{INDEX_FILE} is kept by Claude Code: write the note itself, and every index finds it')
        if CONFLICT in name:
            raise Refused(f'{path} is a conflict copy: write the note it is a copy of')
        if expected_hash is None:
            _check_new_name(name)
        # The bound on the note comes ahead of its parse, and again on what is written, which `source` lengthened.
        data = _encoded(content)
        bare = expected_hash is not None and not has_front_matter(content)
        if not bare:
            data = _encoded(_signed(content, source))

        def work(until: float) -> str:
            with self._directory(segments[:-1]) as directory:
                temporary = f'{TEMPORARY}{secrets.token_hex(16)}.tmp'
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
                try:
                    with _opened(temporary, flags, directory) as descriptor:
                        os.fchmod(descriptor, MODE)
                        with os.fdopen(descriptor, 'wb', closefd=False) as stream:
                            stream.write(data)
                        os.fsync(descriptor)
                        self._put(directory, temporary, descriptor, path, name, expected_hash, bare, until)
                finally:
                    self._remove(directory, temporary)
            return hashlib.sha256(data).hexdigest()

        try:
            return self._answered(work)
        except _Busy:
            raise
        except Unavailable as error:
            raise Unavailable(
                f'{error}. The write may still land: read the note back before writing it again'
            ) from error

    def _put(
        self,
        directory: int,
        temporary: str,
        descriptor: int,
        path: str,
        name: str,
        expected_hash: str | None,
        bare: bool,
        until: float,
    ) -> None:
        """Put `temporary`, open as `descriptor`, in place as `name`, where `name` is what `expected_hash` says and `until` has not passed.

        `bare` is whether `temporary` has no front matter, which only a file that has none is replaced with.
        """
        if not self._swap.acquire(timeout=max(0, until - time.monotonic())):
            raise Unavailable(self._silence())
        try:
            if expected_hash is None:
                for other in os.listdir(directory):
                    if other != name and _alike(other) == _alike(name):
                        raise Refused(
                            f'{path} is one file with {other} on some machines: write that note, or name it anew'
                        )
                if len(self._walk()[0]) >= MAX_NOTES:
                    raise Refused(f'the memory holds {MAX_NOTES} notes, and takes no more: replace one instead')
                self._in_time(until)
                try:
                    os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                except FileExistsError as error:
                    raise Refused(f'{path} exists: read it, and write with the hash it was read with') from error
                return
            current = self._note(directory, path, name)
            if current.hash != expected_hash:
                raise Refused(f'{path} has changed since it was read: its hash is now {current.hash}. Read it again')
            if bare and has_front_matter(current.data.decode(errors='replace')):
                raise Refused(f'{path} opens with front matter, and what replaces it needs to as well')
            if current.mode != MODE:
                os.fchmod(descriptor, current.mode)
            self._in_time(until)
            os.rename(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            self._swap.release()

    @staticmethod
    def _remove(directory: int, temporary: str) -> None:
        """Remove `temporary`, which a rename has taken away already."""
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            return

    def _document(self, path: str) -> Document:
        segments = note_segments(path)
        with self._directory(segments[:-1]) as directory:
            file = self._note(directory, path, segments[-1])
        try:
            return Document(path, file.data.decode(), file.hash)
        except UnicodeDecodeError as error:
            raise Refused(f'{path} is not UTF-8 text') from error

    def _note(self, directory: int, path: str, name: str) -> _File:
        try:
            return _file(directory, name)
        except FileNotFoundError as error:
            raise Refused(f'there is no note {path}') from error

    @contextmanager
    def _directory(self, segments: tuple[str, ...]) -> Generator[int]:
        """The directory `segments` name under the root, open, no link followed below the root."""
        descriptor = os.open(self.root, _DIRECTORY)
        try:
            for depth, segment in enumerate(segments, start=1):
                try:
                    below = os.open(segment, _DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                except OSError as error:
                    if _is_no_note(error) or isinstance(error, FileNotFoundError):
                        raise Refused(f'there is no directory {"/".join(segments[:depth])}') from error
                    raise
                os.close(descriptor)
                descriptor = below
            yield descriptor
        finally:
            os.close(descriptor)

    def _walk(self) -> tuple[list[_Note], list[str]]:
        """Every note under the root and the path of every conflict copy, both by path, reading only the notes that changed since the last walk."""
        notes: dict[str, tuple[_Version, _Note]] = {}
        conflicts: list[str] = []
        pending: list[tuple[str, ...]] = [()]
        while pending:
            above = pending.pop()
            try:
                with self._directory(above) as directory, os.scandir(directory) as entries:
                    for entry in entries:
                        if not _visible(entry.name):
                            continue
                        path = '/'.join((*above, entry.name))
                        if entry.is_dir(follow_symlinks=False):
                            pending.append((*above, entry.name))
                        elif not entry.name.endswith('.md') or not entry.is_file(follow_symlinks=False):
                            continue
                        elif CONFLICT in entry.name:
                            conflicts.append(path)
                        elif (note := self._listed(directory, path, entry)) is not None:
                            notes[path] = note
            except Refused:
                # Another writer took the directory away since its parent was listed.
                continue
            except PermissionError:
                # One directory nobody here may open does not take the rest away.
                if not above:
                    raise
        self._notes = notes
        return [note for _, (_, note) in sorted(notes.items())], sorted(conflicts)

    def _listed(self, directory: int, path: str, entry: os.DirEntry[str]) -> tuple[_Version, _Note] | None:
        """The note at `path`, parsed again only where its file changed, or `None` where another writer has taken it away."""
        try:
            version = _version(entry.stat(follow_symlinks=False))
            known = self._notes.get(path)
            if known is not None and known[0] == version:
                return known
            try:
                file = _file(directory, entry.name)
            except (Refused, PermissionError):
                # Over the size bound, or not ours to open: it is listed by its path, and a read of it says why.
                return version, _Note(path, None, None, '')
        except FileNotFoundError:
            return None
        return file.version, _parsed(path, file.data)

    def _silence(self) -> str:
        return f'the memory directory did not answer within {self.deadline:g} seconds'

    def _in_time(self, until: float) -> None:
        if time.monotonic() >= until:
            raise Unavailable(self._silence())

    def _answered[T](self, work: Callable[[float], T]) -> T:
        """What `work` returns, given the moment its time is up, or `Unavailable` where that passes first, the directory fails, or `MAX_CALLS` are in hand."""
        if not self._in_hand.acquire(blocking=False):
            raise _Busy(f'the memory directory has {MAX_CALLS} calls in hand and takes no more until it answers them')
        deadline = self.deadline
        until = time.monotonic() + deadline

        def started() -> T:
            try:
                self._in_time(until)
                return work(until)
            finally:
                self._in_hand.release()

        running: Future[T] = self._threads.submit(started)
        try:
            return running.result(timeout=deadline)
        except TimeoutError as error:
            raise Unavailable(self._silence()) from error
        except OSError as error:
            raise Unavailable(f'the memory directory failed: {error.strerror}') from error
