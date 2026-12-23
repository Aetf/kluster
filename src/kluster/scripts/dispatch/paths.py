"""Owned paths, the sections they narrow a file to, and whether two of them can meet (dispatch.md §1.1, §2 rule 2).

An owned path takes one of these forms:

-   a file, `tests/test_apps_blog.py`, which owns everything under it too
    should it be a directory, since the path alone cannot say which it is;
-   a directory, written with its trailing `/`, which owns everything under it;
-   a pattern, in which `*` and `?` match within one path segment and `**`
    across segments: `tests/test_dispatch_*.py`;
-   a file narrowed to a section, `docs/operations.md#§3.5`, which owns that
    section of the file and leaves the rest of it to others.

A section is named by its number, `§3.5`, or by a heading's whole text.
`sections` reads what a number lands on and which lines that is: `dispatch
gates` holds a change to it, a claim refuses a section it does not find, and
the suites resolve every `§` reference of the prose by it
(`tests/section_numbers.py`).

The comparison errs one way only: two paths it calls disjoint can never touch
the same file, or the same lines of one, while two patterns or two sections it
cannot tell apart are taken to overlap. Two numbers are told apart by
themselves, which rests on no document giving two of them a line in common
unless one is a part of the other; `tests/test_docs_sections.py` holds the
documents to that.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import PurePosixPath

#: The characters that make an owned path a pattern.
_GLOB = re.compile(r'[*?]')

#: A number as a section carries it, `3.5`.
_NUMBER = r'\d+(?:\.\d+)*'
#: A section named by its number, `§3.5`.
_NUMBERED = re.compile(rf'§(?P<number>{_NUMBER})')
#: The number the name of a section opens with, `§3.5` in `§3.5 The whole cluster`.
_NUMBERED_OPENING = re.compile(rf'§{_NUMBER}(?!\w|\.\d)')
#: A markdown heading: its level and its text.
_HEADING = re.compile(r'^(?P<level>#{1,6})[ \t]+(?P<name>.*?)[ \t]*#*[ \t]*$')
#: The number a heading's text opens with.
_HEADING_NUMBER = re.compile(rf'§?(?P<number>{_NUMBER})\.?(?:\s|$)')
#: A bold label, `**§3.5 …**`, to the end of its number.
_LABEL = re.compile(rf'\*\*§(?P<number>{_NUMBER})(?!\w|\.\d)')
#: What stands before a label that opens a line's text: its indentation, and a list marker or none.
_LEAD = re.compile(r'[ \t]*(?P<marker>(?:[-*+]|\d+[.)])[ \t]+)?')
#: An item of a numbered list that stands in no other.
_ITEM = re.compile(r'^(?P<lead>(?P<number>\d+)\.\s+)')
#: A fenced block's opening line, and its marker.
_FENCE = re.compile(r'^\s*(?P<marker>`{3,}|~{3,})[^`]*$')

#: The first and the last line of a section, counted from 1.
Lines = tuple[int, int]


class PathRefused(ValueError):
    """An owned path that is not one of the module's forms."""


def _unfenced(lines: Sequence[str]) -> list[str]:
    """`lines` with every line of a fenced block, its delimiters included, left empty.

    A fence closes on a line of its own character, at least as long as the
    one that opened it, with nothing else on it, so a block that quotes a
    shorter fence is one block.
    """
    read: list[str] = []
    marker = ''
    for line in lines:
        opened = None if marker else _FENCE.match(line)
        read.append('' if marker or opened else line)
        if opened is not None:
            marker = opened['marker']
        elif marker and re.fullmatch(rf'\s*{re.escape(marker[0])}{{{len(marker)},}}\s*', line):
            marker = ''
    return read


def _headings(read: Sequence[str]) -> list[tuple[Lines, str]]:
    """Each heading of the unfenced lines `read`: the lines of its section, and its text.

    The section runs to the line before the next heading of the same or a higher level.
    """
    found = [
        (at, len(heading['level']), heading['name'])
        for at, line in enumerate(read, start=1)
        if (heading := _HEADING.match(line)) is not None
    ]
    return [
        ((at, next((other - 1 for other, above, _ in found[index:] if above <= level), len(read))), name)
        for index, (at, level, name) in enumerate(found, start=1)
    ]


def _width(lead: str) -> int:
    return len(lead.expandtabs(4))


def _nested(one: str, other: str) -> bool:
    """Whether two section numbers are the same, or one is a part of the other: `3` and `3.5`."""
    return f'{one}.'.startswith(f'{other}.') or f'{other}.'.startswith(f'{one}.')


def sections(text: str) -> dict[str, tuple[Lines, ...]]:
    """Every number a `§` reference into the markdown `text` lands on, with the lines of each section that carries it.

    A number is carried by the headings whose text opens with it. Where none
    does, it is carried by the bold labels, `**§3.5 …**`, that open a list
    item or a paragraph. Under a numbered heading with neither a heading nor
    a label beneath its number, an item of a numbered list carries the
    heading's number and its own, `§0.4`.

    A heading's section runs to the line before the next heading of the same
    or a higher level. A label's, and an item's, ends before the first of the
    line that leaves its list item, the next label that is no part of it, and
    the next heading of any level.

    A label elsewhere in a line, and the parent of a number, are landed on
    too. Where nothing carries the number, it has no lines.
    """
    lines = text.split('\n')
    read = _unfenced(lines)
    found: dict[str, list[Lines]] = {}
    #: The number of the heading each line stands under, None where that heading has none.
    under: dict[int, str | None] = {}
    for (first, last), name in _headings(read):
        number = _HEADING_NUMBER.match(name)
        under[first] = number['number'] if number is not None else None
        if number is not None:
            found.setdefault(number['number'], []).append((first, last))
    #: Each label that carries its number, by its line, with the column its text opens at.
    labels: dict[int, tuple[str, int]] = {}
    landed = set(found)
    for at, line in enumerate(read, start=1):
        for label in _LABEL.finditer(line):
            lead = _LEAD.fullmatch(line[: label.start()])
            opens = lead and (lead['marker'] or at == 1 or at - 1 in under or not read[at - 2].strip())
            if lead and opens and label['number'] not in found:
                labels[at] = (label['number'], _width(lead[0]))
            landed.add(label['number'])

    def end(first: int, number: str, width: int) -> int:
        """The last line of what opens at line `first` with its text at column `width`."""
        for at in range(first + 1, len(lines) + 1):
            line = lines[at - 1]
            left = line.strip() and _width(line[: len(line) - len(line.lstrip())]) < width
            if left or at in under or (at in labels and not labels[at][0].startswith(f'{number}.')):
                return at - 1
        return len(lines)

    for at, (number, width) in labels.items():
        found.setdefault(number, []).append((at, end(at, number, width)))
    parents = {'.'.join(parts[:depth]) for parts in (n.split('.') for n in landed) for depth in range(1, len(parts))}
    heading: str | None = None
    for at, line in enumerate(read, start=1):
        heading = under.get(at, heading)
        item = _ITEM.match(line)
        if item is not None and heading is not None and heading not in parents:
            number = f'{heading}.{item["number"]}'
            found.setdefault(number, []).append((at, end(at, number, _width(item['lead']))))
    return {number: tuple(places) for number, places in ({n: [] for n in landed | parents} | found).items()}


def section_places(text: str, section: str) -> Sequence[Lines]:
    """The lines of every section of the markdown `text` that goes by the name `section`.

    A section is named by its number, `§3.5`, which `sections` places, or by
    a heading's whole text.
    """
    numbered = _NUMBERED.fullmatch(section)
    if numbered is not None:
        return sections(text).get(numbered['number'], ())
    return [place for place, name in _headings(_unfenced(text.split('\n'))) if name == section.strip()]


def section_number(section: str) -> str | None:
    """The number, `§3.5`, that the name `section` opens with; None where it opens with none."""
    opening = _NUMBERED_OPENING.match(section)
    return opening[0] if opening is not None else None


def section_lines(text: str, section: str) -> Lines | str:
    """The first and last line of `section` in the markdown `text`; why not, where it has no one section."""
    places = section_places(text, section)
    if len(places) != 1:
        return f'{"no" if not places else "more than one"} section goes by that name'
    return places[0]


def _sections_meet(one: str, other: str, text: str | None) -> bool:
    """Whether two sections of a file, `text` where it can be read, can share a line.

    Two numbers meet where one is a part of the other. A heading's text says
    nothing of what stands inside what, so a pair with one in it is compared
    by its lines, and meets where either section has none to read.
    """
    if one == other:
        return True
    numbers = _NUMBERED.fullmatch(one), _NUMBERED.fullmatch(other)
    if numbers[0] is not None and numbers[1] is not None:
        return _nested(numbers[0]['number'], numbers[1]['number'])
    if text is None:
        return True
    places = section_lines(text, one), section_lines(text, other)
    if isinstance(places[0], str) or isinstance(places[1], str):
        return True
    return places[0][0] <= places[1][1] and places[1][0] <= places[0][1]


@dataclass(frozen=True)
class OwnedPath:
    """One owned path. `path` is the file, directory or pattern; `section` the narrowing."""

    path: str
    section: str | None = None

    @classmethod
    def parse(cls, text: str) -> OwnedPath:
        path, hash_, section = text.partition('#')
        if hash_ and not section:
            raise PathRefused(f'{text!r} names an empty section')
        if not path or path.startswith('/') or '..' in PurePosixPath(path).parts or '\\' in path or '[' in path:
            raise PathRefused(f'{text!r} is not a path relative to the repository root')
        owned = cls(path=path, section=section or None)
        if owned.section is not None and (owned.directory or owned.pattern):
            raise PathRefused(f'{text!r} narrows a directory or a pattern to a section; only a file has sections')
        return owned

    def __str__(self) -> str:
        return self.path if self.section is None else f'{self.path}#{self.section}'

    @property
    def directory(self) -> bool:
        return self.path.endswith('/')

    @property
    def pattern(self) -> bool:
        return _GLOB.search(self.path) is not None

    @property
    def prefix(self) -> str:
        """The literal part every file it owns starts with."""
        found = _GLOB.search(self.path)
        return self.path if found is None else self.path[: found.start()]

    @cached_property
    def _regex(self) -> re.Pattern[str]:
        out: list[str] = []
        for token in re.split(r'(\*\*|\*|\?)', self.path):
            out.append({'**': '.*', '*': '[^/]*', '?': '[^/]'}.get(token, re.escape(token)))
        return re.compile(''.join(out))

    @property
    def plain(self) -> bool:
        """Neither a directory nor a pattern: a file, or a directory written without its `/`."""
        return not (self.directory or self.pattern)

    def owns(self, file: str) -> bool:
        """Whether `file`, a path some change touches, is one this path owns some of."""
        if self.directory:
            return file.startswith(self.path)
        if self.pattern:
            return self._regex.fullmatch(file) is not None
        return file == self.path or file.startswith(f'{self.path}/')

    def overlaps(self, other: OwnedPath, text_of: Callable[[str], str | None] | None = None) -> bool:
        """Whether this path and `other` can own part of the same file.

        `text_of` is the text of a path in some tree, None where it holds no
        such file; it is asked where two sections of one file cannot be told
        apart by their names.
        """
        if self.plain and other.plain:
            if self.path == other.path:
                if self.section is None or other.section is None:
                    return True
                return _sections_meet(self.section, other.section, text_of(self.path) if text_of is not None else None)
            return self.owns(other.path) or other.owns(self.path)
        if self.plain:
            return other.overlaps(self)
        if other.plain:
            return self.owns(other.path) or self._prefixes_nest(OwnedPath(f'{other.path}/'))
        return self._prefixes_nest(other)

    def _depths(self) -> tuple[int, int | None]:
        """The fewest and the most segments of a file this directory or pattern owns; None for no most."""
        segments = self.path.rstrip('/').count('/') + 1
        if self.directory:
            return segments + 1, None
        return (segments, None) if '**' in self.path else (segments, segments)

    def _prefixes_nest(self, other: OwnedPath) -> bool:
        """Whether two directories or patterns can own one file, judged by depth and literal prefix."""
        (low, high), (other_low, other_high) = self._depths(), other._depths()
        if (high is not None and high < other_low) or (other_high is not None and other_high < low):
            return False
        return self.prefix.startswith(other.prefix) or other.prefix.startswith(self.prefix)
